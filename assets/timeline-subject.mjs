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

// Direct image measurements share the original video clock and timeline region.
export function imageMotionEditor({$,context,update,attempt,prepareOriginal,seek,draw}) {
    let drag=null;
    const settings=()=>context().region?.image_motion||{backend:'cotracker',signal:'vertical',seed_ms:context().at,invert:false,gap_mode:'repeat',max_gap_ms:1500};
    const active=()=>{const c=context();return c.region?.method==='image_motion'&&c.editable&&!c.busy&&!c.region.locked?c:null;};
    const patch=values=>update({image_motion:{...settings(),...values}});
    $('trackingMethod').onchange=()=>attempt(()=>{
        const c=context();drag=null;$('imageMotionTool').value='review';
        if($('trackingMethod').value==='image_motion'){
            prepareOriginal();update({method:'image_motion',anchor:'image_motion',additional_anchors:[],person:0,rois:[[0,0,1,1]],settings:{},automatic:undefined,candidate_people:undefined,mask_anchor:undefined,isolate_subject:false,image_motion:settings()});
        }else update({method:'sam3d',anchor:'pelvis',image_motion:undefined});
    });
    for(const [id,key] of [['imageMotionBackend','backend'],['imageMotionSignal','signal'],['imageMotionInvert','invert'],['imageMotionGap','gap_mode']])
        $(id).onchange=()=>attempt(()=>patch({[key]:key==='invert'?$(id).checked:$(id).value}));
    $('imageMotionMaxGap').onchange=()=>attempt(()=>patch({max_gap_ms:Number($('imageMotionMaxGap').value)}));
    $('imageMotionSmoothing').onchange=()=>attempt(()=>update({smoothing_ms:Number($('imageMotionSmoothing').value)}));
    $('imageMotionTool').onchange=()=>{
        drag=null;prepareOriginal();
        const s=settings();if($('imageMotionTool').value.startsWith('reference')&&s.target)seek(s.seed_ms);
        draw();
    };
    $('imageMotionGo').onclick=()=>seek(settings().seed_ms);
    $('imageMotionClearReference').onclick=()=>attempt(()=>{const s={...settings()};delete s.reference;update({image_motion:s});});
    function render(){
        const c=context(),r=c.region,image=r?.method==='image_motion';
        $('trackingMethodRow').hidden=!r;
        $('imageMotionSettings').hidden=!image;
        if(!r)return;
        $('trackingMethod').value=image?'image_motion':'sam3d';
        $('trackingMethod').disabled=c.busy||r.locked;
        if(!image)return;
        const s=settings();$('imageMotionBackend').value=s.backend;$('imageMotionSignal').value=s.signal;
        $('imageMotionInvert').checked=!!s.invert;$('imageMotionSmoothing').value=r.smoothing_ms;
        $('imageMotionGap').value=s.gap_mode||'hold';$('imageMotionMaxGap').value=s.max_gap_ms??1500;
        for(const el of $('imageMotionSettings').querySelectorAll('input,button,select'))el.disabled=c.busy||r.locked;
        $('imageMotionMaxGap').disabled=c.busy||r.locked||$('imageMotionGap').value==='hold';
        $('imageMotionGo').disabled=!s.target;
        $('imageMotionClearReference').disabled=c.busy||r.locked||!s.reference;
        const atSeed=Math.abs(c.at-s.seed_ms)<.01;
        $('imageMotionStatus').textContent=!s.target?'Pause on a clear frame, then mark a target point or draw a region.':
            `Reference at ${(s.seed_ms/1000).toFixed(3)} s · ${s.reference?'relative to reference':'camera movement included'}${atSeed?'':' · Go to reference to see or edit marks'}`;
    }
    return {render,cancel(){drag=null;$('imageMotionTool').value='review';},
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
                const s={...settings(),[key]:box};
                if(key==='target'){if(Math.abs(s.seed_ms-d.at)>.01)delete s.reference;s.seed_ms=d.at;}
                update({image_motion:s});
            });
            $('imageMotionTool').value='review';draw();return true;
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
