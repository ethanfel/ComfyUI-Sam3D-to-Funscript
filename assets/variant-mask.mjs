// Paint in source-frame coordinates. SAM2Matting propagates this single seed.
export function variantMaskEditor(host,{onSave,onChange=()=>{}}){
    const dialog=document.createElement('dialog');dialog.className='vv-mask-editor';
    dialog.setAttribute('aria-labelledby','vv-painter-title');
    dialog.innerHTML=`<div class="vv-bar"><strong id="vv-painter-title" class="vv-grow">Draw initial mask</strong><button data-mask="close">Close · keep drawing</button></div>
      <p class="vv-note">Paint the subject in the original video that should change. The green area will be replaced; the rest of the source is kept. SAM2Matting follows this mask through the clip.</p>
      <div class="vv-bar"><label>Frame time (s) <input data-mask="time" type="number" min="0" step="0.041667"></label><button data-mask="frame">Load frame</button><span data-mask="frame-note" class="vv-note"></span></div>
      <div class="vv-bar vv-mask-tools"><button data-mask="paint" aria-pressed="true">Paint</button><button data-mask="erase" aria-pressed="false">Erase</button><button data-mask="outline" aria-pressed="false">Outline</button><button data-mask="fill" disabled>Fill outline</button><label>Brush <input data-mask="brush" type="range" min="1" max="180" value="35"><output data-mask="brush-size">35 px</output></label><button data-mask="undo" disabled>Undo</button><button data-mask="redo" disabled>Redo</button><button data-mask="clear">Clear mask</button></div>
      <div class="vv-mask-viewport"><canvas data-mask="canvas" aria-label="Paint the source video subject" tabindex="0"></canvas></div>
      <div class="vv-bar"><label>Zoom <input data-mask="zoom" type="range" min="100" max="400" step="25" value="100"><output data-mask="zoom-size">100%</output></label><label><input data-mask="only" type="checkbox"> Mask only</label><span class="vv-note">Outline: click around the subject, then Fill outline. Ctrl/⌘ Z undoes.</span></div>
      <p data-mask="status" class="vv-status" role="status"></p><div class="vv-bar"><button data-mask="save" class="vv-primary">Save initial mask</button><button data-mask="discard">Discard drawing</button><span class="vv-note">Then choose Create mask to track it through the video.</span></div>`;
    host.append(dialog);
    const $=name=>dialog.querySelector(`[data-mask="${name}"]`),canvas=$('canvas'),ctx=canvas.getContext('2d');
    const frame=document.createElement('canvas'),mask=document.createElement('canvas'),tint=document.createElement('canvas');
    const mc=mask.getContext('2d',{willReadFrequently:true}),tc=tint.getContext('2d');
    const video=document.createElement('video');video.muted=true;video.preload='auto';video.playsInline=true;
    const drafts=new Map();let current=null,history=[],redo=[],base=null,tool='paint',stroke=null,outline=[],ready=false,saving=false,loading=null,loadEpoch=0,raf=0;
    const status=(message,error=false)=>{$('status').textContent=message;$('status').classList.toggle('error',error);};
    const changed=()=>{drafts.set(current.key,{src:current.src,time:current.time,history:[...history],redo:[...redo],outline:[...outline],base,tool});onChange();};
    function buttons(){
        const locked=!ready||saving;
        for(const el of dialog.querySelectorAll('button,input'))el.disabled=locked;
        $('close').disabled=saving;$('discard').disabled=saving;
        $('undo').disabled=locked||!(history.length||outline.length);$('redo').disabled=locked||!redo.length;
        $('fill').disabled=locked||outline.length<3;
        const hasDrawing=outline.length||history.length?outline.length||history.at(-1)?.type!=='clear':!!base;
        $('time').disabled=$('frame').disabled=locked||!!hasDrawing;
        $('save').disabled=locked||!!outline.length;
        $('frame-note').textContent=hasDrawing?'Clear the mask before choosing another frame.':current?`Drawing at ${current.time.toFixed(3)} s`:'';
        for(const name of ['paint','erase','outline'])$(name).setAttribute('aria-pressed',String(name===tool));
    }
    function apply(command){
        if(command.type==='clear'){mc.clearRect(0,0,mask.width,mask.height);return;}
        mc.globalCompositeOperation=command.erase?'destination-out':'source-over';mc.fillStyle=mc.strokeStyle='#fff';
        mc.lineCap=mc.lineJoin='round';mc.lineWidth=command.size;mc.beginPath();
        command.points.forEach(([x,y],i)=>i?mc.lineTo(x,y):mc.moveTo(x,y));
        if(command.type==='outline'){mc.closePath();mc.fill();}
        else if(command.points.length===1){const [x,y]=command.points[0];mc.arc(x,y,command.size/2,0,Math.PI*2);mc.fill();}
        else mc.stroke();
        mc.globalCompositeOperation='source-over';
    }
    function rebuild(){
        mc.clearRect(0,0,mask.width,mask.height);if(base)mc.drawImage(base,0,0,mask.width,mask.height);
        for(const command of history)apply(command);
    }
    function paint(){
        raf=0;if(!ready)return;
        ctx.clearRect(0,0,canvas.width,canvas.height);
        if($('only').checked){ctx.fillStyle='#000';ctx.fillRect(0,0,canvas.width,canvas.height);ctx.drawImage(mask,0,0);}
        else{
            ctx.drawImage(frame,0,0);tc.clearRect(0,0,tint.width,tint.height);tc.drawImage(mask,0,0);
            tc.globalCompositeOperation='source-in';tc.fillStyle='#55efad';tc.fillRect(0,0,tint.width,tint.height);tc.globalCompositeOperation='source-over';
            ctx.globalAlpha=.55;ctx.drawImage(tint,0,0);ctx.globalAlpha=1;
        }
        if(outline.length){
            const scale=canvas.width/Math.max(1,canvas.getBoundingClientRect().width);
            ctx.strokeStyle='#ffe89a';ctx.fillStyle='#ffe89a';ctx.lineWidth=2*scale;ctx.beginPath();
            outline.forEach(([x,y],i)=>i?ctx.lineTo(x,y):ctx.moveTo(x,y));ctx.stroke();
            for(const [x,y]of outline){ctx.beginPath();ctx.arc(x,y,3*scale,0,Math.PI*2);ctx.fill();}
        }
    }
    function redraw(){if(!raf)raf=requestAnimationFrame(paint);}
    function fit(){
        if(!canvas.width||!dialog.open)return;const view=dialog.querySelector('.vv-mask-viewport');
        const scale=Math.min((view.clientWidth-20)/canvas.width,(view.clientHeight-20)/canvas.height)*Number($('zoom').value)/100;
        canvas.style.width=Math.max(1,canvas.width*scale)+'px';canvas.style.height=Math.max(1,canvas.height*scale)+'px';
        $('zoom-size').textContent=$('zoom').value+'%';redraw();
    }
    const resize=new ResizeObserver(fit);resize.observe(dialog.querySelector('.vv-mask-viewport'));
    function waitFor(test,signal){
        return new Promise((resolve,reject)=>{
            const events=['loadedmetadata','loadeddata','seeked','canplay','error'];
            const finish=error=>{clearTimeout(timer);for(const name of events)video.removeEventListener(name,check);signal.removeEventListener('abort',abort);error?reject(error):resolve();};
            const check=()=>{if(video.error)finish(Error('Cannot read this video frame.'));else if(test())finish();};
            const abort=()=>finish(new DOMException('Frame request cancelled.','AbortError'));
            const timer=setTimeout(()=>finish(Error('The frame took too long to load. Try again.')),20000);
            for(const name of events)video.addEventListener(name,check);signal.addEventListener('abort',abort,{once:true});
            signal.aborted?abort():check();
        });
    }
    async function loadFrame(time,seed=null){
        loading?.abort();loading=new AbortController();const {signal}=loading,generation=++loadEpoch;
        ready=false;buttons();status('Loading the source frame…');
        try{
            await waitFor(()=>video.readyState>=1,signal);
            time=Math.max(0,Math.min(Math.round(time*24)/24,Math.max(0,video.duration-1/24)));
            video.currentTime=time;await waitFor(()=>!video.seeking&&video.readyState>=2,signal);
            if(generation!==loadEpoch)return;
            const scale=Math.min(1,2048/Math.max(video.videoWidth,video.videoHeight));
            for(const c of [canvas,frame,mask,tint]){c.width=Math.round(video.videoWidth*scale);c.height=Math.round(video.videoHeight*scale);}
            frame.getContext('2d').drawImage(video,0,0,frame.width,frame.height);
            current.time=time;$('time').value=time.toFixed(3);$('time').max=String(video.duration);
            if(seed){
                const image=new Image();image.src=seed;await image.decode();if(generation!==loadEpoch)return;
                base=document.createElement('canvas');base.width=mask.width;base.height=mask.height;const bc=base.getContext('2d');
                bc.drawImage(image,0,0,base.width,base.height);const pixels=bc.getImageData(0,0,base.width,base.height);
                for(let i=0;i<pixels.data.length;i+=4){const alpha=pixels.data[i];pixels.data[i]=pixels.data[i+1]=pixels.data[i+2]=255;pixels.data[i+3]=alpha;}
                bc.putImageData(pixels,0,0);
            }
            ready=true;rebuild();fit();paint();buttons();status('Paint over the whole subject. Use Erase to clean the edges, or Outline to fill a shape.');
        }catch(error){if(generation===loadEpoch&&error.name!=='AbortError'){status(error.message,true);buttons();$('frame').disabled=$('time').disabled=false;}}
    }
    const point=event=>{const r=canvas.getBoundingClientRect();return [Math.max(0,Math.min(canvas.width,(event.clientX-r.left)*canvas.width/r.width)),Math.max(0,Math.min(canvas.height,(event.clientY-r.top)*canvas.height/r.height))];};
    canvas.onpointerdown=event=>{
        if(!ready||saving||event.button!==0)return;event.preventDefault();canvas.focus();
        if(tool==='outline'){outline.push(point(event));changed();buttons();redraw();return;}
        canvas.setPointerCapture(event.pointerId);
        stroke={type:'brush',erase:tool==='erase',size:Number($('brush').value),points:[point(event)]};apply(stroke);redraw();
    };
    canvas.onpointermove=event=>{
        if(!stroke)return;const previous=stroke.points.at(-1),next=point(event);stroke.points.push(next);
        apply({...stroke,points:[previous,next]});redraw();
    };
    function finishStroke(){if(!stroke)return;history.push(stroke);stroke=null;redo=[];rebuild();changed();buttons();redraw();}
    canvas.onpointerup=finishStroke;canvas.onpointercancel=finishStroke;canvas.onlostpointercapture=finishStroke;
    for(const name of ['paint','erase','outline'])$(name).onclick=()=>{tool=name;if(outline.length){outline=[];changed();}buttons();redraw();};
    $('fill').onclick=()=>{if(outline.length<3)return;history.push({type:'outline',points:outline});outline=[];redo=[];rebuild();changed();buttons();redraw();};
    $('undo').onclick=()=>{if(outline.length)outline.pop();else if(history.length)redo.push(history.pop());rebuild();changed();buttons();redraw();};
    $('redo').onclick=()=>{if(redo.length)history.push(redo.pop());rebuild();changed();buttons();redraw();};
    $('clear').onclick=()=>{outline=[];history.push({type:'clear'});redo=[];rebuild();changed();buttons();redraw();};
    $('frame').onclick=()=>{
        const time=Number($('time').value);if(!Number.isFinite(time)||time<0){status('Choose a valid frame time.',true);return;}
        history=[];redo=[];base=null;drafts.delete(current.key);onChange();void loadFrame(time);
    };
    $('brush').oninput=()=>{$('brush-size').textContent=$('brush').value+' px';};$('zoom').oninput=fit;$('only').onchange=redraw;
    const close=()=>{if(saving)return;finishStroke();loading?.abort();loadEpoch++;video.pause();video.removeAttribute('src');video.load();dialog.close();};
    $('close').onclick=close;dialog.oncancel=event=>{event.preventDefault();close();};
    $('discard').onclick=()=>{if(saving)return;drafts.delete(current.key);stroke=null;close();onChange();};
    $('save').onclick=async()=>{
        if(!ready||saving)return;finishStroke();const pixels=mc.getImageData(0,0,mask.width,mask.height).data;
        let nonempty=false;for(let i=3;i<pixels.length;i+=4)if(pixels[i]){nonempty=true;break;}
        if(!nonempty){status('Paint the subject before saving the initial mask.',true);return;}
        const png=document.createElement('canvas');png.width=mask.width;png.height=mask.height;const pc=png.getContext('2d');
        pc.fillStyle='#000';pc.fillRect(0,0,png.width,png.height);pc.drawImage(mask,0,0);
        saving=true;buttons();status('Saving the initial mask and its frame time…');
        try{
            const blob=await new Promise(resolve=>png.toBlob(resolve,'image/png'));if(!blob)throw Error('Could not encode the mask.');
            await onSave({key:current.key,blob,time:current.time});drafts.delete(current.key);saving=false;close();onChange();
        }catch(error){saving=false;changed();buttons();status(error.message,true);}
    };
    dialog.onkeydown=event=>{
        event.stopPropagation();const typing=['INPUT','TEXTAREA'].includes(event.target.tagName);
        if(!typing&&(event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==='z'){
            event.preventDefault();const button=$(event.shiftKey?'redo':'undo');if(!button.disabled)button.click();
        }
        if(!typing&&event.key==='Enter'&&outline.length>=3){event.preventDefault();$('fill').click();}
    };
    return {
        hasDraft:key=>drafts.has(key),
        async open(options){
            if(saving)return;loading?.abort();current={...options};const saved=drafts.get(options.key);
            if(saved?.src===options.src){history=[...saved.history];redo=[...saved.redo];base=saved.base;current.time=saved.time;outline=[...saved.outline];tool=saved.tool;}
            else{history=[];redo=[];base=null;outline=[];tool='paint';}
            stroke=null;ready=false;$('zoom').value='100';$('only').checked=false;$('brush-size').textContent=$('brush').value+' px';
            dialog.showModal();buttons();video.src=options.src;
            await loadFrame(current.time,saved?null:options.seed);
        },
        close,
    };
}
