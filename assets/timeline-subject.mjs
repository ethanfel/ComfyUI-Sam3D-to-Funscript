// Visual person rectangles share the original source coordinates used by SAM3D.
export function subjectEditor({$,context,update,attempt,draw,prepareOriginal}) {
    let drag=null,strictNext=false;
    const active=()=>{const c=context();return c.region&&c.visible&&$('subjectDetails').open&&!c.busy&&!c.region.locked&&c.editable?c:null;};
    function render(){
        const c=context(),r=c.region;if(!r)return;
        const disabled=c.busy||r.locked;
        $('person').replaceChildren(...r.rois.map((_,i)=>new Option(`Person ${i} · region ${i+1}`,String(i))));$('person').value=r.person;
        $('person').disabled=disabled;$('subjectTool').disabled=disabled||!c.editable;$('showPersonRegions').disabled=false;
        $('cropPerson').disabled=disabled;$('personZoom').disabled=c.stabilized;
        $('isolateSubject').checked=!!r.isolate_subject;$('isolateSubject').disabled=disabled;
        $('subjectHelp').textContent=c.editable?'Crop around the intended person, covering their movement in this section. Keep useful body context; split the section if the subject moves outside the crop.':'Pause on the original source to draw person regions.';
        const enabled=r.settings?.enabled_axes||['L0','L1','L2','R0','R1','R2'];
        for(const input of $('axisChoices').querySelectorAll('input')){input.checked=enabled.includes(input.value);input.disabled=disabled;}
        $('strokeInvert').checked=!!r.settings?.axis_settings?.L0?.invert;$('strokeInvert').disabled=disabled;
    }
    $('subjectDetails').ontoggle=()=>{if(!$('subjectDetails').open){drag=null;strictNext=false;$('subjectTool').value='review';draw();}};
    $('subjectTool').onchange=()=>{drag=null;strictNext=false;draw();};$('showPersonRegions').onchange=draw;
    $('personZoom').onchange=draw;
    $('isolateSubject').onchange=()=>attempt(()=>update({isolate_subject:$('isolateSubject').checked}));
    $('cropPerson').onclick=()=>{
        const c=context();if(!c.region||c.busy||c.region.locked)return;
        prepareOriginal();drag=null;strictNext=true;$('subjectDetails').open=true;
        $('subjectTool').value='replace';$('showPersonRegions').checked=true;draw();
    };
    $('axisChoices').onchange=()=>attempt(()=>{
        const r=context().region,enabled_axes=[...$('axisChoices').querySelectorAll('input:checked')].map(e=>e.value);
        if(!enabled_axes.length)throw new Error('Enable at least one output axis.');
        update({settings:{...r.settings,enabled_axes}});
    });
    $('strokeInvert').onchange=()=>attempt(()=>{const r=context().region;update({settings:{...r.settings,axis_settings:{...r.settings.axis_settings,L0:{...r.settings.axis_settings?.L0,invert:$('strokeInvert').checked}}}});});
    return {render,cancel(){drag=null;strictNext=false;$('subjectTool').value='review';},
        previewCrop(){
            const c=context(),r=c.region;
            if(!r||c.stabilized||!$('personZoom').checked||$('subjectTool').value!=='review')return null;
            const box=r.rois[r.person], [w,h]=c.size;
            return box?[box[0]*w,box[1]*h,box[2]*w,box[3]*h]:null;
        },
        down(p){const c=active(),tool=$('subjectTool').value;if(!c||!p||tool==='review')return false;drag={id:c.region.id,start:p,end:p,tool,strict:strictNext,person:c.region.person,rois:structuredClone(c.region.rois)};return true;},
        move(p){if(!drag)return false;if(p)drag.end=p;draw();return true;},
        up(){
            if(!drag)return false;const d=drag;drag=null;const c=active();
            if(!c||d.id!==c.region.id)return true;
            const [w,h]=c.size,a=d.start,b=d.end,rect=[Math.min(a[0],b[0])/w,Math.min(a[1],b[1])/h,Math.abs(a[0]-b[0])/w,Math.abs(a[1]-b[1])/h];
            if(rect[2]*w>=3&&rect[3]*h>=3)attempt(()=>{const rois=d.rois,person=d.tool==='add'?rois.length:d.person;rois[person]=rect;update({rois,person,...(d.strict?{isolate_subject:true}:{})});if(d.strict)$('personZoom').checked=true;});
            strictNext=false;$('subjectTool').value='review';draw();return true;
        },
        overlay(ctx,map){
            const c=context(),r=c.region;if(!r||c.stabilized||!$('showPersonRegions').checked)return;
            const [w,h]=c.size,pixel=p=>[map.ox+(p[0]-map.crop[0])*map.scale,map.oy+(p[1]-map.crop[1])*map.scale];
            ctx.save();ctx.beginPath();ctx.rect(map.ox,map.oy,map.crop[2]*map.scale,map.crop[3]*map.scale);ctx.clip();
            ctx.lineWidth=1.5;ctx.font='12px system-ui';
            r.rois.forEach((box,i)=>{const [x,y]=pixel([box[0]*w,box[1]*h]);ctx.strokeStyle=ctx.fillStyle=i===r.person?'#ffdb84':'#82bde6';ctx.strokeRect(x,y,box[2]*w*map.scale,box[3]*h*map.scale);ctx.fillText(`Person ${i}`,x+5,y+15);});
            if(drag){const a=pixel(drag.start),b=pixel(drag.end);ctx.strokeStyle='#9be8d1';ctx.strokeRect(a[0],a[1],b[0]-a[0],b[1]-a[1]);}
            ctx.restore();
        }
    };
}

export function imageTargetSettings(region,result,info){
    if(!Number.isFinite(result.at_ms)||result.at_ms<region.start_ms||result.at_ms>=region.end_ms||result.width!==info.width||result.height!==info.height)throw new Error('Target placement does not match this source region.');
    if(!result.target)return null;
    for(const mark of [result.target,result.reference].filter(Boolean))if(!Array.isArray(mark.point)||mark.point.length!==2||mark.point.some((v,i)=>!Number.isFinite(v)||v<0||v>=[info.width,info.height][i]))throw new Error('Target placement is outside the source image.');
    const settings={...region.image_motion,seed_ms:result.at_ms,target:[...result.target.point]};
    delete settings.reference;
    if(result.reference)settings.reference=[...result.reference.point];
    if(['rotation','scale'].includes(settings.signal)||settings.signal==='distance'&&!settings.reference)settings.signal='auto';
    return settings;
}

export function trackingDefault(){try{return localStorage.getItem('s3f-tracking-default')==='cotracker'?'cotracker':'sam3d';}catch{return 'sam3d';}}
export function imageMotionDefaults(at){return {backend:'cotracker',signal:'vertical',seed_ms:at,invert:false,gap_mode:'repeat',max_gap_ms:1500,auto_target:true,target_kind:'auto'};}
export function imageMotionPatch(at){return {method:'image_motion',anchor:'image_motion',additional_anchors:[],person:0,rois:[[0,0,1,1]],settings:{},automatic:undefined,candidate_people:undefined,mask_anchor:undefined,isolate_subject:false,image_motion:imageMotionDefaults(at)};}

// Direct image measurements share the original video clock and timeline region.
export function imageMotionEditor({$,context,update,attempt,prepareOriginal,seek,draw}) {
    let drag=null,lastRegion=null;
    const singleSignals=new Map();
    const settings=()=>context().region?.image_motion||imageMotionDefaults(context().at);
    const active=()=>{const c=context();return c.region?.method==='image_motion'&&c.editable&&!c.busy&&!c.region.locked?c:null;};
    const patch=values=>update({image_motion:{...settings(),...values}});
    $('trackingMethod').onchange=()=>attempt(()=>{
        const c=context();drag=null;$('imageMotionTool').value='review';
        if($('trackingMethod').value==='image_motion'){
            prepareOriginal();update({...imageMotionPatch(c.at),image_motion:settings()});
        }else update({method:'sam3d',anchor:'pelvis',image_motion:undefined,...(c.region?.automatic?{automatic:{...c.region.automatic,method:'sam3d',suggest:false}}:{})});
    });
    $('trackingDefault').onclick=()=>attempt(()=>{
        const method=$('trackingMethod').value==='sam3d'?'sam3d':'cotracker';
        localStorage.setItem('s3f-tracking-default',method);localStorage.setItem('s3f-automatic-method',method);
        $('automaticMethod').value=method;$('automaticMethod').dispatchEvent(new Event('change'));render();
    });
    $('imageMotionAutoEnabled').onchange=()=>attempt(()=>{const enabled=$('imageMotionAutoEnabled').checked;patch({auto_target:enabled});});
    $('imageMotionAutoKind').onchange=()=>attempt(()=>{lastRegion=null;patch({target_kind:$('imageMotionAutoKind').value});});
    for(const [id,key] of [['imageMotionBackend','backend'],['imageMotionSignal','signal'],['imageMotionInvert','invert'],['imageMotionGap','gap_mode']])
        $(id).onchange=()=>attempt(()=>{if(key==='signal'&&$(id).value!=='distance')singleSignals.set(context().region.id,$(id).value);patch({[key]:key==='invert'?$(id).checked:$(id).value});});
    $('imageMotionMaxGap').onchange=()=>attempt(()=>patch({max_gap_ms:Number($('imageMotionMaxGap').value)}));
    $('imageMotionSmoothing').onchange=()=>attempt(()=>update({smoothing_ms:Number($('imageMotionSmoothing').value)}));
    function chooseTool(tool){
        const c=context();if(!c.region||c.busy||c.region.locked)return;
        if(tool.startsWith('reference')&&!settings().target){attempt(()=>{throw new Error('Place the target before its reference.');});return;}
        const at=c.at>=c.region.start_ms&&c.at<c.region.end_ms?c.at:c.region.start_ms;
        if(c.region.method!=='image_motion'){
            if(tool==='review')return;
            attempt(()=>update(imageMotionPatch(at)));if(context().region?.method!=='image_motion')return;
        }
        $('imageMotionTool').value=tool;drag=null;prepareOriginal();if(at!==c.at)seek(at);
        const s=settings();if($('imageMotionTool').value.startsWith('reference')&&s.target)seek(s.seed_ms);
        render();draw();
    }
    $('imageMotionTool').onchange=()=>chooseTool($('imageMotionTool').value);
    for(const button of $('imageMotionManual').querySelectorAll('[data-motion-tool]'))button.onclick=()=>chooseTool(button.dataset.motionTool);
    $('imageMotionGo').onclick=()=>seek(settings().seed_ms);
    $('imageMotionClearReference').onclick=()=>attempt(()=>{const s={...settings(),auto_target:false};delete s.reference;if(s.signal==='distance')s.signal=singleSignals.get(context().region.id)||'vertical';update({image_motion:s});});
    function render(){
        const c=context(),r=c.region,image=r?.method==='image_motion';
        $('trackingMethodRow').hidden=!r;
        $('imageMotionSettings').hidden=!image;
        const automatic=!image&&r?.automatic?.method==='cotracker';
        $('imageMotionManual').hidden=!(image||automatic);
        if(!r)return;
        const disabled=c.busy||r.locked;
        for(const el of $('imageMotionManual').querySelectorAll('input,button,select'))el.disabled=disabled;
        for(const button of $('imageMotionManual').querySelectorAll('[data-motion-tool]'))button.setAttribute('aria-pressed',String($('imageMotionTool').value===button.dataset.motionTool));
        const s=settings();
        $('imageMotionTrack').disabled=disabled||r.enabled===false||(image&&!s.auto_target&&!s.target);
        $('imageMotionReference').disabled=disabled||!s.target;
        $('imageMotionGo').disabled=disabled||!s.target;
        $('imageMotionClearReference').disabled=disabled||!s.reference;
        $('imageMotionSignal').disabled=disabled||!image;$('imageMotionInvert').disabled=disabled||!image;
        if(automatic){$('imageMotionSignal').value='vertical';$('imageMotionInvert').checked=false;$('imageMotionStatus').textContent='Mark a target to correct this scene manually, or Track region to use automatic placement.';}

        $('trackingMethod').querySelector('[value=auto_cotracker]').hidden=!automatic;
        $('trackingMethod').value=automatic?'auto_cotracker':image?'image_motion':'sam3d';
        $('trackingMethod').disabled=c.busy||r.locked;
        const isDefault=trackingDefault()===(image||automatic?'cotracker':'sam3d');
        $('trackingDefault').textContent=isDefault?'Default ✓':'Use by default';$('trackingDefault').setAttribute('aria-pressed',String(isDefault));$('trackingDefault').disabled=c.busy||isDefault;
        if(!image)return;
        if(lastRegion!==r.id){$('imageMotionAutoStatus').textContent='Process all finds targets automatically when enabled. Preview keeps the current frame.';lastRegion=r.id;}
        $('imageMotionBackend').value=s.backend;$('imageMotionSignal').value=s.signal;
        $('imageMotionInvert').checked=!!s.invert;$('imageMotionSmoothing').value=r.smoothing_ms;
        $('imageMotionGap').value=s.gap_mode||'hold';$('imageMotionMaxGap').value=s.max_gap_ms??1500;
        $('imageMotionAutoEnabled').checked=!!s.auto_target;$('imageMotionAutoKind').value=s.target_kind||'auto';
        for(const el of $('imageMotionSettings').querySelectorAll('input,button,select'))el.disabled=c.busy||r.locked;
        $('imageMotionAuto').disabled=c.busy||r.locked||r.enabled===false||c.at<r.start_ms||c.at>=r.end_ms;
        $('imageMotionMaxGap').disabled=c.busy||r.locked||$('imageMotionGap').value==='hold';
        $('imageMotionGo').disabled=c.busy||r.locked||!s.target;
        $('imageMotionClearReference').disabled=c.busy||r.locked||!s.reference;
        const atSeed=Math.abs(c.at-s.seed_ms)<.01;
        $('imageMotionStatus').textContent=!s.target?'Place a target, optionally add a reference, then Track region.':
            `Marks at ${(s.seed_ms/1000).toFixed(3)} s · ${s.reference?'target + reference':"target only · add a reference or choose direction"}${atSeed?'':' · Go to marks to edit'}`;
    }
    return {render,cancel(){drag=null;$('imageMotionTool').value='review';for(const button of $('imageMotionManual').querySelectorAll('[data-motion-tool]'))button.setAttribute('aria-pressed','false');},
        down(p){
            const c=active(),tool=$('imageMotionTool').value;if(!c||!p||tool==='review')return false;
            if(c.at<c.region.start_ms||c.at>=c.region.end_ms){attempt(()=>{throw new Error('Choose a frame inside this region.');});return true;}
            if(tool.startsWith('reference')&&Math.abs(c.at-settings().seed_ms)>.01){attempt(()=>{throw new Error('Go to the target reference frame before marking the reference.');});return true;}
            drag={id:c.region.id,at:c.at,tool,start:p,end:p};return true;
        },
        move(p){if(!drag)return false;if(p)drag.end=p;draw();return true;},
        up(){
            if(!drag)return false;const d=drag;drag=null;const c=active();if(!c||d.id!==c.region.id)return true;
            attempt(()=>{
                const isPoint=d.tool.endsWith('point'),key=d.tool.startsWith('reference')?'reference':'target';
                const box=isPoint?d.start:[Math.min(d.start[0],d.end[0]),Math.min(d.start[1],d.end[1]),Math.abs(d.start[0]-d.end[0]),Math.abs(d.start[1]-d.end[1])];
                if(!isPoint&&Math.min(box[2],box[3])<8)throw new Error('Draw a region at least 8 pixels wide and high.');
                const s={...settings(),[key]:box,auto_target:false};
                if(key==='target'){if(Math.abs(s.seed_ms-d.at)>.01)delete s.reference;s.seed_ms=d.at;}
                if(s.reference){if(s.signal!=='distance')singleSignals.set(c.region.id,s.signal);s.signal='distance';}
                else if(s.signal==='distance')s.signal=singleSignals.get(c.region.id)||'vertical';
                if(isPoint&&['rotation','scale'].includes(s.signal))s.signal='auto';
                update({image_motion:s});
                $('imageMotionTool').value=key==='target'&&!s.reference?'reference_point':d.tool;
                render();
            });
            draw();return true;
        },
        overlay(ctx,map){
            const c=context();if(c.region?.method!=='image_motion'||c.stabilized||!map)return;
            const s=settings(),to=p=>[map.ox+(p[0]-map.crop[0])*map.scale,map.oy+(p[1]-map.crop[1])*map.scale];
            ctx.save();ctx.font='12px system-ui';ctx.lineWidth=2;
            if(Math.abs(c.at-s.seed_ms)<.01)for(const [key,color] of [['target','#ffd47a'],['reference','#83c4ff']]){
                const box=s[key];if(!box)continue;const [x,y]=to(box);ctx.strokeStyle=ctx.fillStyle=color;
                if(box.length===4)ctx.strokeRect(x,y,box[2]*map.scale,box[3]*map.scale);
                else{ctx.beginPath();ctx.arc(x,y,5,0,Math.PI*2);ctx.stroke();}
                ctx.fillText(key==='target'?'Motion target':'Reference',x+6,y-7);
            }
            if(drag){const a=to(drag.start),b=to(drag.end);ctx.strokeStyle='#b6edd9';ctx.strokeRect(a[0],a[1],b[0]-a[0],b[1]-a[1]);}
            ctx.restore();
        }
    };
}
