import {AXES, evaluate, roundEven, validateReference, autoFitAxis, rebuildAxis, reduceActions, clampActions} from "./curve.mjs";

const geometryFields = ["points", "pixels", "times_ms", "segments"];
const sourceFields = ["metadata", "config", "scripts", "metrics", "warnings", "valid", "raw", "processed", "orientation_hints", "anchor_indices", "references"];
const contexts = new WeakMap();
const copy = value => structuredClone(value);

export function audioSyncRegions(project) {
    const context=project?.metadata?.processing_timeline;
    return (context?.audio_sync_regions??context?.plan?.tracking??[])
        .filter(r=>r.audio_sync&&r.enabled!==false&&Number.isFinite(r.start_ms)&&r.end_ms>r.start_ms);
}

export function initializeTimeline(project) {
    if (!project.timeline) {
        const data = Object.fromEntries(sourceFields.filter(key => key in project).map(key => [key, project[key]]));
        // Curves and calibration remain editable; the source snapshot stays unchanged.
        for (const key of ["config", "scripts", "metrics", "references"]) if (key in data) data[key] = copy(data[key]);
        const label = `project_0 · ${data.config.target_anchor.replaceAll("_", " ")} · person ${data.config.target_person}`;
        project.timeline = {version: 1, sources: [{id: "project_0", label, geometry: "base", data}],
            geometries: {}, tracks: [], main: Object.fromEntries(Object.keys(project.scripts).map(axis =>
                [axis, {assembled: false, source: "project_0", regions: []}])), active: "main", selection: [0, 0]};
        newTrack(project, "project_0", Object.hasOwn(data.scripts, "L0") ? "L0" : Object.keys(data.scripts)[0]);
    }
    const timeline = project.timeline;
    if (timeline.version !== 1 || !Array.isArray(timeline.sources) || !timeline.sources.length || !Array.isArray(timeline.tracks)) throw new Error("Unsupported track project");
    if (new Set(timeline.sources.map(s => s.id)).size !== timeline.sources.length || new Set(timeline.tracks.map(t => t.id)).size !== timeline.tracks.length) throw new Error("Duplicate project or track IDs");
    timeline.latest ??= Object.fromEntries(timeline.sources.map(s=>[s.input??s.id.split("@")[0],s.id]));
    for (const source of timeline.sources) {
        if (!sourceProject(project, source.id).times_ms?.length) throw new Error("Missing track pose data");
    }
    for (const track of timeline.tracks) {
        if (!AXES.includes(track.axis) || !sourceProject(project, track.source).scripts[track.axis]) throw new Error("Unknown track axis");
        if (track.window) windowProject(project, track.source, track.window);
        validateReference(track.script);
        if(track.curve_actions)validateReference({actions:track.curve_actions},{unbounded:true});
        else if(!track.edited&&!track.locked&&!track.window) {
            const data=sourceProject(project,track.source);
            // Fresh image detections still have their unclipped measurements.
            // Upgrade untouched lanes only; authored/locked curves need the
            // explicit Regenerate action so opening a draft never erases edits.
            if(data.metadata.image_motion&&JSON.stringify(track.settings)===JSON.stringify(data.config.axis_settings[track.axis])
                    &&JSON.stringify(track.script.actions)===JSON.stringify(data.scripts[track.axis].actions)) {
                initializeSourceCurve(track,data);
            }
        }
    }
    if (timeline.active !== "main" && !timeline.tracks.some(t => t.id === timeline.active)) timeline.active = "main";
    timeline.selection_track ??= timeline.active === "main" ? null : timeline.active;
    if (!timeline.tracks.some(t=>t.id===timeline.selection_track)) timeline.selection_track=null;
    timeline.selection ??= [0, 0];
    project.metrics ??= {};
    return timeline;
}

export function trackLabel(project, track) {
    if (!track) return null;
    // Processing reruns replace the source snapshot while older sessions keep
    // the row's original name. Resolve automatic labels from that exact source.
    // Locked rows still resolve their own snapshot, never a newer source.
    // A custom name or a local-fit row remains the user's label.
    if (track.custom_name || track.window) return track.name;
    const source = project.timeline.sources.find(source => source.id === track.source);
    const region = source?.data?.metadata?.processing_region;
    const candidate=source?.data?.metadata?.automatic_candidate;
    return region?.name ? `${region.name} · ${source.data.config.target_anchor.replaceAll('_', ' ')}${region.candidate_people?` · person ${source.data.config.target_person}`:''}${candidate?.suggested?' · suggested':''}` : track.name;
}

export function processingTrackState(project, track) {
    const source = project.timeline.sources.find(source => source.id === track?.source);
    if (!source?.data?.metadata?.processing_region?.id) return '';
    return Object.values(project.timeline.latest).includes(source.id) ? 'Latest detection' : 'Previous detection';
}

export function latestTrack(project, track) {
    if(!track||track.window)return track;
    const sources=new Map(project.timeline.sources.map(s=>[s.id,s])),old=sources.get(track.source);
    const region=old?.data?.metadata?.processing_region;
    if(!region)return track;
    const latest=new Set(Object.values(project.timeline.latest));
    if(latest.has(track.source))return track;
    const candidates=project.timeline.tracks.filter(t=>{
        const s=sources.get(t.source),r=s?.data?.metadata?.processing_region;
        return latest.has(t.source)&&!t.window&&t.axis===track.axis&&r&&s.data.config.target_person===old.data.config.target_person;
    });
    const sameInput=old.input?candidates.filter(t=>sources.get(t.source).input===old.input):[];
    const sameAnchor=candidates.filter(t=>sources.get(t.source).data.config.target_anchor===old.data.config.target_anchor);
    const exact=sameAnchor.filter(t=>{const r=sources.get(t.source).data.metadata.processing_region;return r.id===region.id||['start_ms','end_ms'].every(k=>Math.round(r[k])===Math.round(region[k]));});
    if(sameInput.length||exact.length){const matches=sameInput.length?sameInput:exact;return matches.length===1?matches[0]:track;}
    // Splitting or replacing several scenes changes the boundaries as well as the ID.
    if(candidates.some(t=>sources.get(t.source).data.metadata.processing_region.id===region.id))return track;
    const range=t=>{const r=sources.get(t.source).data.metadata.processing_region;return [r.start_ms,r.end_ms].every(Number.isFinite)?[r.start_ms,r.end_ms]:trackCoverage(project,t);};
    const [start,end]=range(track);
    const overlaps=candidates.filter(t=>{const [a,b]=range(t);return b>a&&a<end&&b>start;});
    const anchors=overlaps.filter(t=>sameAnchor.includes(t)),matches=anchors.length?anchors:overlaps;
    return matches.length===1?matches[0]:track;
}

export function recreatedTrackChoices(project, previous) {
    const replacements = new Map();
    if (!previous?.timeline) return replacements;
    const entries = value => {
        const latest = new Set(Object.values(value.timeline.latest));
        const sources = new Map(value.timeline.sources.map(source => [source.id, source]));
        return value.timeline.tracks.map(track => {
            const source = sources.get(track.source);
            return {track, source, region: source?.data?.metadata?.processing_region, current: latest.has(track.source)};
        }).filter(entry => entry.region?.id);
    };
    const old = entries(previous), next = entries(project);
    const oldRegions = new Set(old.filter(e => e.current).map(e => e.region.id));
    const currentRegions = new Set(next.filter(e => e.current).map(e => e.region.id));
    for (const entry of old) {
        if(entry.current&&!entry.track.window){
            const replacement=latestTrack(project,entry.track);
            if(replacement.id!==entry.track.id){replacements.set(entry.track.id,replacement.id);continue;}
        }
        if (!entry.current || entry.track.window || currentRegions.has(entry.region.id)) continue;
        // A newly created region at the same interval replaces the displayed
        // detection. Names do not identify regions, and saved curves stay intact.
        let candidates = next.filter(e => e.current && !e.track.window && !oldRegions.has(e.region.id) &&
            e.source.data.config.target_person === entry.source.data.config.target_person &&
            e.track.axis === entry.track.axis && ['start_ms', 'end_ms'].every(key =>
                Number.isFinite(entry.region[key]) && Math.round(e.region[key]) === Math.round(entry.region[key])));
        const sameAnchor = candidates.filter(e => e.source.data.config.target_anchor === entry.source.data.config.target_anchor&&
            e.source.data.config.target_person === entry.source.data.config.target_person);
        if (sameAnchor.length) candidates = sameAnchor;
        if (candidates.length === 1) replacements.set(entry.track.id, candidates[0].track.id);
    }
    return replacements;
}

export function sourceChoices(project) {
    const latest=new Set(Object.values(project.timeline.latest));
    return project.timeline.sources.filter(source=>!source.data.metadata?.manual_only).map(source=>{
        const input=source.input??source.id.split("@")[0],config=source.data.config;
        const label=`${source.data.metadata?.processing_region?.name || input} · ${config.target_anchor.replaceAll("_"," ")} · person ${config.target_person}`;
        return {id:source.id,current:latest.has(source.id),label:latest.has(source.id)?`${label} · latest`:`${label} · saved ${source.id.split("@")[1]?.slice(0,8)??"original"}`};
    });
}

export function missingLatestSources(project) {
    return sourceChoices(project).filter(source=>source.current&&!project.timeline.tracks.some(t=>t.source===source.id&&!t.window));
}

export function defaultTrackSource(project, track) {
    const choices=sourceChoices(project);
    return missingLatestSources(project)[0]?.id||choices.find(s=>s.current&&s.id===track?.source)?.id||choices.find(s=>s.current)?.id||track?.source||choices[0]?.id;
}

export function restoreLatestTracks(project, axis='L0') {
    return missingLatestSources(project).map(source=>newTrack(project,source.id,axis));
}

export function visibleTrackRanges(project, currentId) {
    const ranges=project.timeline.tracks.map(track=>{const [start,end]=trackCoverage(project,track);return {id:track.id,start,end,previous:processingTrackState(project,track)==='Previous detection'};});
    const latest=ranges.filter(r=>!r.previous);
    return ranges.flatMap(range=>{
        let parts=[{id:range.id,start:range.start,end:range.end}];
        if(!range.previous||range.id===currentId)return parts;
        // Keep old-only coverage, but old scene boundaries must not split a new full-length result.
        for(const replacement of latest)parts=parts.flatMap(part=>{
            if(replacement.end<=part.start||replacement.start>=part.end)return [part];
            return [part.start<replacement.start?{...part,end:replacement.start}:null,part.end>replacement.end?{...part,start:replacement.end}:null].filter(Boolean);
        });
        return parts;
    }).sort((a,b)=>a.start-b.start||a.end-b.end);
}

function cached(project, key, create) {
    let cache = contexts.get(project);
    if (!cache) contexts.set(project, cache = new Map());
    if (!cache.has(key)) cache.set(key, create());
    return cache.get(key);
}

export function sourceProject(project, id) {
    return cached(project, `source:${id}`, () => {
        const source = project.timeline.sources.find(s => s.id === id);
        if (!source) throw new Error(`Missing source project: ${id}`);
        const geometry = source.geometry === "base" ? Object.fromEntries(geometryFields.map(key => [key, project[key]])) : project.timeline.geometries[source.geometry];
        if (!geometry) throw new Error(`Missing geometry for ${id}`);
        const data={schema: project.schema, ...source.data, ...geometry};
        const end=data.metadata.processing_coverage?.at(-1)?.[1];
        // Older image-motion results kept the whole video duration. Bound their
        // editing context too, so regeneration cannot append an out-of-region hold.
        if(Number.isFinite(end))data.metadata={...data.metadata,duration_ms:Math.min(data.metadata.duration_ms,end)};
        return data;
    });
}

function nextTrackId(project) {
    let n = 0;
    while (project.timeline.tracks.some(t => t.id === `track_${n}`)) ++n;
    return `track_${n}`;
}

function initializeSourceCurve(track,data) {
    if(!data.metadata.image_motion||data.metrics?.[track.axis]?.split_retained)return;
    track.curve_actions=rebuildAxis(data,track.axis,{unbounded:true}).actions;
    track.script={...track.script,actions:clampActions(track.curve_actions)};
}

export function newTrack(project, source, axis) {
    const timeline = project.timeline, data = sourceProject(project, source);
    if (!data.scripts[axis]) axis = Object.keys(data.scripts)[0];
    const track = {id: nextTrackId(project), name: timeline.sources.find(s => s.id === source).label, source, axis,
        settings: copy(data.config.axis_settings[axis]), script: copy(data.scripts[axis])};
    initializeSourceCurve(track,data);
    timeline.tracks.push(track);
    return track;
}

export function assignTrack(project, track, source, axis) {
    if (track.locked) throw new Error("Unlock this track before changing its source or axis");
    const data = sourceProject(project, source);
    if (!data.scripts[axis]) axis = Object.keys(data.scripts)[0];
    if(!track.custom_name&&/^project_\d+ · .+ · person \d+(?: · updated)?$/.test(track.name)){
        const input=project.timeline.sources.find(s=>s.id===source).input??source.split("@")[0];
        track.name=`${input} · ${data.config.target_anchor.replaceAll("_"," ")} · person ${data.config.target_person}`;
    }
    track.source = source; track.axis = axis;
    track.settings = copy(data.config.axis_settings[axis]); track.script = copy(data.scripts[axis]);
    delete track.curve_actions;
    initializeSourceCurve(track,data);
    delete track.metrics;
    delete track.window;
    delete track.patterns;
    // A reassigned lane needs a fresh auto-direction cache; other lanes retain theirs.
    contexts.get(project)?.delete(track);
}

export function trackProject(project, track) {
    const source = windowProject(project, track.source, track.window);
    const data = cached(project, track, () => ({...source, config: {...source.config, axis_settings: {...source.config.axis_settings}}, scripts: {...source.scripts}, metrics: {}}));
    data.config.axis_settings[track.axis] = track.settings;
    data.scripts[track.axis] = track.curve_actions?{...track.script,actions:track.curve_actions}:track.script;
    return data;
}

export function editProject(project, outputAxis, active = project.timeline.active) {
    const track = project.timeline.tracks.find(t => t.id === active);
    if (track) return {data: trackProject(project, track), axis: track.axis, track};
    const source = sourceProject(project, project.timeline.main[outputAxis].source);
    const data = cached(project, `main:${outputAxis}`, () => ({...source, config: {...source.config}}));
    data.config.axis_settings = project.config.axis_settings; data.scripts = project.scripts; data.metrics = project.metrics;
    return {data, axis: outputAxis, track: null};
}

export function mainPoseProject(project, axis, time) {
    const main = project.timeline.main[axis], region = main.regions.find(r => time >= r.start && time < r.end);
    if (!region) return editProject(project, axis, "main");
    const source = windowProject(project, region.source, region.window);
    const data = cached(project, region, () => ({...source, config: {...source.config,
        axis_settings: {...source.config.axis_settings, [region.axis]: region.settings}}}));
    data.config.axis_settings[region.axis] = region.settings;
    return {data, axis: region.axis};
}

export function timelineState(project) {
    const {tracks, main, active, selection, selection_track, selection_lane} = project.timeline;
    return {tracks, main, active, selection, selection_track, selection_lane};
}

export function selectionTrack(project) {
    return project.timeline.tracks.find(t=>t.id===project.timeline.selection_track)??null;
}

export function trackCopyAxes(project, track) {
    const scripts = track ? sourceProject(project, track.source).scripts : {};
    const available = AXES.filter(axis => scripts[axis] && project.scripts[axis] && project.timeline.main[axis]);
    return {updated: available.filter(axis => !project.timeline.main[axis].locked),
        locked: available.filter(axis => project.timeline.main[axis].locked)};
}

export function selectionProblem(project, track, whole=false) {
    if(!track)return "Choose a source row with Edit or Shift-drag its curve.";
    const axes=trackCopyAxes(project,track);
    if(!axes.updated.length)return axes.locked.length?`Main ${axes.locked.join(", ")} locked. Unlock an axis to copy into main.`:"No source axes are enabled in main.";
    if(whole)return "";
    const [start,end]=project.timeline.selection,coverage=trackCoverage(project,track);
    if(![start,end].every(Number.isFinite)||end<=start)return "Shift-drag a time range or set In and Out.";
    if(start<coverage[0]||end>coverage[1])return `Select within this source: ${(coverage[0]/1000).toFixed(3)}–${(coverage[1]/1000).toFixed(3)} s.`;
    return "";
}

export function restoreTimeline(project, state) {
    Object.assign(project.timeline, state);
    contexts.delete(project);
}

export function trackCoverage(project, track) {
    const source = sourceProject(project, track.source);
    // A pose timestamp marks the start of its frame. The final value is held
    // through duration_ms, including that frame's display duration. Fitted
    // tracks retain their chosen window even when its edges fall between frames.
    const start = track.window?.[0] ?? Math.max(source.times_ms[0],source.metadata.processing_coverage?.[0]?.[0]??source.times_ms[0]);
    const end = track.window?.[1] ?? source.metadata.duration_ms ?? source.times_ms.at(-1);
    return [roundEven(start), Math.min(roundEven(end), roundEven(project.metadata.duration_ms))];
}

// Selecting a source cannot extend into time that source never analysed. Main
// keeps the full video range, even when a source is remembered for copying.
export function boundedSelection(project, start, end, lane=project.timeline.active) {
    const track=project.timeline.tracks.find(t=>t.id===lane);
    const [low,high]=track?trackCoverage(project,track):[0,roundEven(project.metadata.duration_ms)];
    return [start,end].map(t=>Math.max(low,Math.min(high,roundEven(t)))).sort((a,b)=>a-b);
}

export function sceneCutTimes(project) {
    const times=project.metadata.scene_cuts?.times_ms;
    if(!Array.isArray(times))return [];
    return [...new Set(times.filter(t=>Number.isFinite(t)&&t>=0&&t<=project.metadata.duration_ms))].sort((a,b)=>a-b);
}

// Existing knots on each side are pinned when a boundary falls between them;
// no rounded boundary sample is inserted into an authored curve.
export function reductionBoundaries(project, track, axis, extraCuts=[]) {
    return curveBoundaries(project,track,axis,extraCuts,false);
}

// Cleanup follows the edited signal through repaired losses. Pinning those
// joins to the old baseline would pull each repaired stroke back down/up.
// Reduction still retains their knots, and the original loss shading remains.
export function normalizationBoundaries(project, track, axis, extraCuts=[]) {
    return curveBoundaries(project,track,axis,extraCuts,true);
}

function curveBoundaries(project, track, axis, extraCuts, continuousRepairs) {
    const data=track?trackProject(project,track):project,target=track||project.timeline.main[axis];
    const repairs=continuousRepairs?(target.patterns||[]).filter(p=>['Repaired tracking gap','Repaired selection'].includes(p.name)):[];
    const times=[...sceneCutTimes(project),...extraCuts,...(track?trackCoverage(project,track):[0,project.metadata.duration_ms])];
    for(const r of target.regions||[])times.push(r.start,r.end,r.start+(r.blend_ms||0),r.end-(r.blend_ms||0));
    for(const p of target.patterns||[])if(!repairs.includes(p))times.push(p.start-1,p.start,p.end,p.end+1);
    const region=data.metadata.processing_region;if(region)times.push(region.start_ms,region.end_ms);
    for(let i=1;i<data.times_ms.length;i++) {
        const before=data.times_ms[i-1],after=data.times_ms[i];
        const repaired=repairs.some(p=>roundEven(before)>=p.start&&roundEven(after)<=p.end);
        if(data.segments[i]!==data.segments[i-1]||after-before>data.config.max_gap_ms||
                (data.valid[i]!==data.valid[i-1]&&!repaired))times.push(before,after);
    }
    return [...new Set(times.filter(Number.isFinite))];
}

function windowProject(project, sourceId, window) {
    const source = sourceProject(project, sourceId);
    if (!window) return source;
    if (!Array.isArray(window) || window.length !== 2 || !window.every(Number.isFinite) || window[0] < 0 || window[1] <= window[0]) throw new Error("Select a nonempty time range for local fitting");
    return cached(project, `window:${sourceId}:${window[0]}:${window[1]}`, () => {
        const start = source.times_ms.findIndex(t => t >= window[0]);
        let end = source.times_ms.findIndex(t => t > window[1]);
        if (end < 0) end = source.times_ms.length;
        if (start < 0 || end - start < 2) throw new Error("Select at least two analysed frames for local fitting");
        const data = {...source, metadata: {...source.metadata, duration_ms: Math.min(window[1], source.metadata.duration_ms)}};
        for (const key of [...geometryFields, "valid", "raw", "processed"]) data[key] = source[key]?.slice(start, end);
        for (const key of ["mask_boxes", "timestamps"]) if (source.metadata[key]) data.metadata[key] = source.metadata[key].slice(start, end);
        data.metadata.analysed_start_ms = data.times_ms[0]; data.metadata.analysed_end_ms = data.times_ms.at(-1);
        data.orientation_hints = (source.orientation_hints || []).filter(h => h.end > start && h.start < end)
            .map(h => ({...h, start: Math.max(0, h.start - start), end: Math.min(end, h.end) - start}));
        // Subtract a local neutral from cached motion, never from the displayed
        // pose coordinates. Each valid span has its own origin across cuts/gaps.
        data.raw = data.raw.map(row => [...row]); data.processed = data.processed.map(row => [...row]);
        if(data.metadata.image_motion)data.metadata.image_motion={...data.metadata.image_motion,signal_origin:0};
        let first = null;
        for (let i = 0; i <= data.times_ms.length; ++i) {
            const good = i < data.times_ms.length && data.valid[i];
            const boundary = i > 0 && i < data.times_ms.length && (data.segments[i] !== data.segments[i - 1] || data.times_ms[i] - data.times_ms[i - 1] > source.config.max_gap_ms);
            if (first !== null && (!good || boundary)) {
                const origin = Array.from({length: 6}, (_, c) => {
                    const values = data.processed.slice(first, i).map(row => row[c]).filter(Number.isFinite).sort((a, b) => a - b);
                    return values.length ? (values[Math.floor((values.length - 1) / 2)] + values[Math.floor(values.length / 2)]) / 2 : 0;
                });
                for (const key of ["raw", "processed"]) for (let j = first; j < i; ++j) data[key][j] = data[key][j].map((v, c) => Number.isFinite(v) ? v - origin[c] : null);
                first = null;
            }
            if (good && first === null) first = i;
        }
        return data;
    });
}

export function fitSelectionTrack(project, track, window) {
    const coverage = trackCoverage(project, track);
    if (!Array.isArray(window) || window.length !== 2 || window[0] < coverage[0] || window[1] > coverage[1]) throw new Error(`Select within this track’s analysis: ${(coverage[0] / 1000).toFixed(3)}–${(coverage[1] / 1000).toFixed(3)} s`);
    const source = windowProject(project, track.source, window), axis = track.axis;
    const data = {...source, config: {...source.config, axis_settings: {...source.config.axis_settings, [axis]: copy(track.settings)}}};
    // A local section has already excluded the unrelated large movements.
    // Retain its complete filtered shape with 5–95 headroom, including peaks.
    data.config.axis_settings[axis] = autoFitAxis(data, axis, true);
    const curve=rebuildAxis(data,axis,{unbounded:true});
    return {id: nextTrackId(project), name: `${trackLabel(project, track)} · selection`, source: track.source, axis, window: [...window],
        settings: data.config.axis_settings[axis], curve_actions:curve.actions, script:{...curve,actions:clampActions(curve.actions)}};
}

// Blend inside the selection. Outside it, preserve the authored main exactly
// (up to integer position rounding at newly introduced boundary samples).
export function spliceActions(main, source, start, end, method = "blend", blendMs = 200, protectedTimes=[], duration=Infinity) {
    if (![start, end, blendMs].every(Number.isFinite) || start < 0 || end <= start || blendMs < 0) throw new Error("Select a nonempty time range and a nonnegative join duration");
    if (!["blend", "cut"].includes(method)) throw new Error("Unknown join method");
    start = Math.round(start); end = Math.round(end);
    if (end <= start) throw new Error("Selection must span at least one millisecond");
    const width = method === "blend" ? Math.min(Math.round(blendMs), Math.floor((end - start) / 2)) : 0;
    // Blend only where existing motion continues outside the replacement.
    const left = start > 0 ? width : 0, right = end < duration ? width : 0;
    const knots = new Set([start, end]);
    for (const action of [...main, ...source]) if (action.at > start && action.at < end) knots.add(action.at);
    if (left) knots.add(start + left);
    if (right) knots.add(end - right);
    const value = time => {
        const weight = Math.max(0, Math.min(1, left ? (time - start) / left : 1, right ? (end - time) / right : 1));
        return evaluate(main, time) * (1 - weight) + evaluate(source, time) * weight;
    };
    const times = [...knots].sort((a, b) => a - b), inside = [];
    function segment(a, b) {
        const mid = Math.floor((a + b) / 2), va = value(a), vb = value(b);
        if (mid > a && mid < b && Math.abs(value(mid) - (va + (vb - va) * (mid - a) / (b - a))) > .25) {
            segment(a, mid); segment(mid, b);
        } else inside.push({at: a, pos: roundEven(value(a))});
    }
    for (let i = 1; i < times.length; ++i) segment(times[i - 1], times[i]);
    inside.push({at: end, pos: roundEven(value(end))});
    const outside = main.filter(a => a.at < start || a.at > end).map(a => ({...a}));
    // One-ms cut guards also prevent an empty/short main from changing everywhere.
    if (!left && start > 0) outside.push({at: start - 1, pos: roundEven(evaluate(main, start - 1))});
    if (!right && end < duration) outside.push({at: end + 1, pos: roundEven(evaluate(main, end + 1))});
    return reduceActions([...new Map([...outside, ...inside].map(a => [a.at, a])).values()].sort((a,b)=>a.at-b.at),
        {start,end,protectedTimes:[...protectedTimes,start+left,end-right]}).actions;
}

export function applyTrack(project, track, outputAxis, {start, end, method = "blend", blendMs = 200, whole = false} = {}) {
    const main = project.timeline.main[outputAxis], duration = roundEven(project.metadata.duration_ms);
    if (main.locked) throw new Error("Unlock the main track before replacing its curve");
    const coverage = trackCoverage(project, track);
    if (!whole && (start < coverage[0] || end > coverage[1])) throw new Error(`Select within this track’s analysis: ${(coverage[0] / 1000).toFixed(3)}–${(coverage[1] / 1000).toFixed(3)} s`);
    const script = whole ? copy(track.script) : {...project.scripts[outputAxis], actions:
        spliceActions(project.scripts[outputAxis].actions, track.script.actions, start, end, method, blendMs, reductionBoundaries(project,null,outputAxis),duration).filter(a => a.at <= duration)};
    if(whole)script.actions=reduceActions(script.actions,{protectedTimes:reductionBoundaries(project,track,track.axis)}).actions;
    start = whole ? 0 : Math.round(start); end = whole ? duration : Math.round(end);
    const regions = whole ? [] : main.regions.flatMap(region => {
        // Funscript time is integer ms; a fractional frame edge must not leave
        // a tiny obsolete section after replacing through the end of a clip.
        const a=roundEven(region.start), b=roundEven(region.end);
        if (b<=a) return [];
        if (b <= start || a >= end) return [region];
        const pieces = [];
        if (a < start) pieces.push({...region, end: start});
        if (b > end) pieces.push({...region, start: end});
        return pieces;
    });
    regions.push({start, end, source: track.source, axis: track.axis, settings: copy(track.settings),
        ...(track.window ? {window: [...track.window]} : {}),
        name: trackLabel(project, track), join: whole ? "whole" : method, blend_ms: whole || method === "cut" ? 0 : Math.min(blendMs, (end - start) / 2)});
    project.scripts[outputAxis] = script;
    if(whole){
        if(track.patterns?.length)main.patterns=copy(track.patterns).map(p=>({...p,before:p.before.length?clampActions(p.before):[]}));else delete main.patterns;
    }else if(main.patterns){
        // A replacement source section supersedes any pattern it intersects.
        main.patterns=main.patterns.filter(p=>p.end+1<start||p.start-1>end);
    }
    main.regions = regions.sort((a, b) => a.start - b.start); main.assembled = true;
    delete project.metrics[outputAxis];
}

// One anchor supplies all matching output axes. The displayed row contributes
// its authored curve; the remaining axes use that row's source project. Prepare
// every result before committing so a bad axis cannot leave a partial insert.
export function copyTrackToMain(project, track, options = {}) {
    const axes = trackCopyAxes(project, track);
    if (!track || !axes.updated.length) throw new Error(selectionProblem(project, track, true));
    const coverage = trackCoverage(project, track);
    if (!options.whole && (options.start < coverage[0] || options.end > coverage[1])) throw new Error("Select within this track’s analysis");
    const data = sourceProject(project, track.source);
    const preview = {...project, scripts: {...project.scripts}, metrics: {...project.metrics},
        timeline: {...project.timeline, main: copy(project.timeline.main)}};
    for (const axis of axes.updated) {
        const lane = axis === track.axis ? (track.curve_actions?{...track,script:{...track.script,actions:clampActions(track.curve_actions)}}:track) : {...track, axis,
            settings: data.config.axis_settings[axis], script: data.scripts[axis]};
        // Local fitting changed only the displayed axis; other axes retain their
        // original calibration and pose context, over the same selected interval.
        if (axis !== track.axis) {delete lane.window;delete lane.patterns;delete lane.curve_actions;}
        validateReference(lane.script);
        applyTrack(preview, lane, axis, options);
        preview.timeline.main[axis].edited = true;
    }
    project.scripts = preview.scripts; project.metrics = preview.metrics;
    project.timeline.main = preview.timeline.main;
    return axes;
}

// Presentation only: retain every source track and its original timestamps.
export function motionSections(ranges, preferred = []) {
    const valid = ranges.filter(r => Number.isFinite(r.start) && Number.isFinite(r.end) && r.end > r.start);
    const edges = [...new Set(valid.flatMap(r => [r.start, r.end]))].sort((a, b) => a - b);
    const rank = new Map([...new Set(preferred)].map((id, i) => [id, i]));
    const sections = [];
    for (let i = 1; i < edges.length; i++) {
        const start = edges[i - 1], end = edges[i];
        const choices = valid.filter(r => r.start <= start && r.end >= end).map(r => r.id);
        if (!choices.length) continue;
        const id = choices.reduce((best, next) => (rank.get(next) ?? Infinity) < (rank.get(best) ?? Infinity) ? next : best);
        const previous = sections.at(-1);
        if (previous?.end === start && previous.id === id && previous.choices.join('\0') === choices.join('\0')) previous.end = end;
        else sections.push({start, end, id, choices});
    }
    return sections;
}

export function sectionAt(sections, time) {
    return sections.find(s => time >= s.start && time < s.end) ?? null;
}
