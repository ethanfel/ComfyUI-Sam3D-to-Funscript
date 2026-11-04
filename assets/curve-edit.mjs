import {evaluate, roundEven, validateReference, reduceActions} from "./curve.mjs";

// Delete authored knots, not video time. Retained neighbors connect linearly;
// keep the two outer anchors so clearing a whole track leaves a valid script.
export function deleteSelectedPoints(actions, start, end, {unbounded=false}={}) {
    validateReference({actions},{unbounded});
    if(![start,end].every(Number.isFinite)||start<0||end<start)throw new Error('Select a time range to delete points.');
    const kept=actions.filter((p,i)=>i===0||i===actions.length-1||p.at<start||p.at>end);
    return {actions:kept.map(p=>({...p})),removed:actions.length-kept.length};
}

// Map each half-stroke by its measured progress, not by elapsed time: a slow
// approach, sharp reversal or plateau keeps its timing and shape. Hysteresis
// prevents small tracking jitters from becoming full-height strokes.
export function normalizeStrokes(actions, {start, end, mode='level', low=0, high=100, strength=1, minSwing=5, protectedTimes=[], unbounded=false}={}) {
    validateReference({actions},{unbounded});
    if (!['level','drift'].includes(mode) || ![start,end,strength,minSwing].every(Number.isFinite) || start<0 || end<=start || strength<0 || strength>1 || minSwing<=0 || minSwing>100)
        throw new Error("Choose a time range, strength 0–100%, and a positive minimum stroke.");
    if (mode==='level'&&(![low,high].every(Number.isFinite)||low<0||high>100||low>=high))
        throw new Error("Choose Low < High within 0–100.");
    const result=actions.map(p=>({...p}));
    const first=actions.findIndex(p=>p.at>=start);
    let last=actions.length-1;while(last>=0&&actions[last].at>end)--last;
    let strokes=0, sections=0;
    function normalize(a,b) {
        if(b-a<3)return;
        const turns=[];
        let direction=0, bottom=a, top=a, peak=a, plateau=a;
        for(let i=a+1;i<=b;i++) {
            const value=actions[i].pos;
            if(!direction) {
                if(value<actions[bottom].pos)bottom=i;
                if(value>actions[top].pos)top=i;
                if(value-actions[bottom].pos>=minSwing){direction=1;peak=plateau=i;}
                else if(actions[top].pos-value>=minSwing){direction=-1;peak=plateau=i;}
                continue;
            }
            const delta=(value-actions[peak].pos)*direction;
            if(delta>=0) {
                if(delta>0||actions[i-1].pos!==value)peak=i;
                plateau=i;
            } else if(-delta>=minSwing) {
                turns.push({first:peak,last:plateau,high:direction===1});
                direction=-direction;peak=plateau=i;
            }
        }
        // A monotone drift or an isolated bump is not a repeating stroke.
        // Drift needs two highs and two lows to separate the envelopes.
        if(turns.length<(mode==='drift'?4:2))return;
        let envelopes;
        if(mode==='drift') {
            envelopes=[false,true].map(high=>turns.filter(turn=>turn.high===high).map(turn=>({
                at:(actions[turn.first].at+actions[turn.last].at)/2,pos:actions[turn.first].pos
            })));
        }
        const anchors=[{i:a,pos:actions[a].pos}];
        for(let n=0;n<turns.length;n++) {
            const turn=turns[n];let target=turn.high?high:low;
            if(mode==='drift') {
                // Interpolate the opposite envelope at this turn. Their
                // midpoint estimates the moving baseline; subtracting it
                // leaves the local amplitude rather than assigning a height.
                const at=(actions[turn.first].at+actions[turn.last].at)/2;
                const opposite=evaluate(envelopes[turn.high?0:1],at);
                target=50+(actions[turn.first].pos-opposite)/2;
            }
            // Keep incomplete edge strokes moving in their original direction
            // even when an unchanged range endpoint lies outside the target band.
            if(n===0)target=turn.high?Math.max(target,actions[a].pos):Math.min(target,actions[a].pos);
            if(n===turns.length-1)target=turn.high?Math.max(target,actions[b].pos):Math.min(target,actions[b].pos);
            anchors.push({i:turn.first,pos:target});
            if(turn.last!==turn.first)anchors.push({i:turn.last,pos:target});
        }
        anchors.push({i:b,pos:actions[b].pos});
        for(let k=1;k<anchors.length;k++) {
            const left=anchors[k-1],right=anchors[k],v0=actions[left.i].pos,dv=actions[right.i].pos-v0;
            for(let i=left.i;i<=right.i;i++) {
                const f=dv?(actions[i].pos-v0)/dv:0;
                const target=left.pos+(right.pos-left.pos)*f;
                const position=actions[i].pos+(target-actions[i].pos)*strength;
                result[i].pos=roundEven(unbounded?position:Math.max(0,Math.min(100,position)));
            }
        }
        strokes+=turns.length-1;sections++;
    }
    if(first>=0&&last>first) {
        // Pin both sides of cuts/gaps and the range edges. No new samples means
        // outside interpolation and the original millisecond clock stay exact.
        let begin=first, scan=first;
        for(const at of [...new Set(protectedTimes.filter(t=>Number.isFinite(t)&&t>actions[first].at&&t<actions[last].at))].sort((a,b)=>a-b)) {
            while(scan<=last&&actions[scan].at<at)scan++;
            const before=actions[scan].at===at?scan:scan-1;
            normalize(begin,before);begin=scan;
        }
        normalize(begin,last);
    }
    const changed=result.reduce((n,p,i)=>n+(p.pos!==actions[i].pos),0);
    return {actions:result,start,end,mode,strokes,sections,changed};
}

// Integrate the piecewise-linear script in time, so smoothing does not depend
// on how densely its author happened to place points. Outside values are held.
export function smoothActions(actions, start, end, windowMs, protectedTimes=[], {unbounded=false}={}) {
    validateReference({actions},{unbounded});
    if (![start, end, windowMs].every(Number.isFinite) || start < 0 || end <= start || windowMs <= 0) throw new Error("Select a nonempty range and a positive smoothing duration in ms.");
    start = roundEven(start); end = roundEven(end);
    if (end <= start) throw new Error("Select at least one millisecond to smooth.");
    const integral = [0], first = actions[0], last = actions.at(-1);
    for (let i = 1; i < actions.length; ++i) integral.push(integral[i - 1] + (actions[i].at - actions[i - 1].at) * (actions[i].pos + actions[i - 1].pos) / 2);
    const area = t => {
        if (t <= first.at) return (t - first.at) * first.pos;
        if (t >= last.at) return integral.at(-1) + (t - last.at) * last.pos;
        let lo = 0, hi = actions.length - 1;
        while (hi - lo > 1) {const mid = (lo + hi) >> 1; if (actions[mid].at <= t) lo = mid; else hi = mid;}
        return integral[lo] + (t - actions[lo].at) * (actions[lo].pos + evaluate(actions, t)) / 2;
    };
    const half = windowMs / 2, fade = Math.min(half, (end - start) / 2);
    const value = t => {
        const blend = Math.max(0, Math.min(1, (t - start) / fade, (end - t) / fade));
        const weight = blend * blend * (3 - 2 * blend), original = evaluate(actions, t);
        return original * (1 - weight) + (area(t + half) - area(t - half)) / windowMs * weight;
    };
    const knots = new Set([start, end]);
    const add = t => {for (const n of [Math.floor(t), Math.ceil(t)]) if (n > start && n < end) knots.add(n);};
    add(start + fade); add(end - fade);
    for (const point of actions) {add(point.at); add(point.at - half); add(point.at + half);}
    const times = [...knots].sort((a,b)=>a-b), inside = [];
    function segment(a, b) {
        const va = value(a), vb = value(b), mid = Math.floor((a+b)/2);
        const curved = [.25,.5,.75].some(f => Math.abs(value(a+(b-a)*f) - (va+(vb-va)*f)) > .25);
        if (mid > a && mid < b && curved) {segment(a,mid); segment(mid,b);}
        else inside.push({at:a,pos:roundEven(unbounded?va:Math.max(0,Math.min(100,va)))});
    }
    for (let i=1;i<times.length;++i) segment(times[i-1],times[i]);
    inside.push({at:end,pos:roundEven(evaluate(actions,end))});
    return reduceActions([...actions.filter(p=>p.at<start),...inside,...actions.filter(p=>p.at>end)],
        {start,end,protectedTimes:[...protectedTimes,start+fade,end-fade],unbounded}).actions;
}
