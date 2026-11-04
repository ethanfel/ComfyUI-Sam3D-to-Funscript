export function folderUpload({folder, saveEdits}) {
    const $=id=>document.getElementById(id);
    const sessionKey=`s3f-dataset-key:${folder}`;
    const validKey=key=>typeof key==='string'&&!!key.trim()&&new TextEncoder().encode(key).length>=16&&new TextEncoder().encode(key).length<=1024;
    let remembered=false, sessionAvailable=true;
    // Also support an already-open workspace loading this module after an update.
    const forget=$('dataset-forget-key')||document.createElement('button');
    if(!forget.id){forget.id='dataset-forget-key';forget.type='button';forget.textContent='Forget key';$('dataset-key-confirm').closest('.controls').append(forget);}
    const keyHint=$('dataset-key-memory')||$('dataset-encryption').querySelector('p.hint');
    try{
        const key=sessionStorage.getItem(sessionKey);
        if(validKey(key)){$('dataset-key').value=$('dataset-key-confirm').value=key;remembered=true;}
        else sessionStorage.removeItem(sessionKey);
    }catch{sessionAvailable=false;}
    function rememberKey(){
        const key=$('dataset-key').value;
        remembered=validKey(key)&&key===$('dataset-key-confirm').value;
        try{if(remembered)sessionStorage.setItem(sessionKey,key);else sessionStorage.removeItem(sessionKey);sessionAvailable=true;}
        catch{sessionAvailable=false;}
        render();
    }
    let state=null, busy=false, parentBusy=false, supported=false, polling=false, initialized=false, generation=0, errorText='';
    async function request(action,body={}) {
        const response=await fetch(new URL(`../folders/${folder}/${action}`,location.href),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),signal:AbortSignal.timeout(30000)});
        if(!response.ok)throw new Error(await response.text());return response.json();
    }
    function render() {
        const locked=busy||state?.busy||['building','scanning','encrypting','verifying','uploading'].includes(state?.job.stage);
        const encrypted=$('dataset-mode').value==='encrypted';
        const combined=state?.combined_uploads===true;
        const videos=state?.encrypted_video_uploads===true&&!!$('dataset-videos');
        const key=$('dataset-key').value,bytes=new TextEncoder().encode(key).length;
        const keyReady=state?.encryption_supported&&state?.encryption_available&&key.trim()&&bytes>=16&&bytes<=1024&&key===$('dataset-key-confirm').value;
        const ready=(!encrypted||!!$('dataset-category').value)&&(!(encrypted||combined)||keyReady);
        $('dataset-upload').disabled=!supported||!state?.video_metadata||parentBusy||locked||!state?.authenticated||!$('dataset-repo').value.trim()||!ready;
        $('dataset-upload').textContent=combined?'Sync to Hugging Face':encrypted?'Upload encrypted to Hugging Face':'Upload to Hugging Face';
        if($('dataset-sync-help'))$('dataset-sync-help').textContent=combined
            ?`One sync: ${encrypted?'the selected encrypted category':'public scripts and metadata'} + all videos and associated audio encrypted. Only new or changed files are uploaded.`
            :state?.incremental_scripts?'Only new or changed scripts and metadata are uploaded.':'Restart ComfyUI to enable combined incremental sync.';
        $('dataset-simulate').hidden=!encrypted;
        $('dataset-simulate').disabled=!supported||parentBusy||locked||!ready;
        if($('dataset-videos')){
            $('dataset-videos').hidden=!videos;
            $('dataset-video-upload').disabled=!supported||parentBusy||locked||!videos||!keyReady||!state?.authenticated||!$('dataset-repo').value.trim();
            $('dataset-video-simulate').disabled=!supported||parentBusy||locked||!videos||!keyReady;
        }
        if($('dataset-cleanup')){
            $('dataset-cleanup').hidden=!state?.dataset_cleanup;
            const unavailable=!supported||parentBusy||locked||!keyReady||!state?.authenticated||!$('dataset-repo').value.trim();
            const preview=state?.job.stage==='cleanup_ready'&&state.job.repo===$('dataset-repo').value.trim();
            $('dataset-cleanup-preview').disabled=!!unavailable;
            $('dataset-cleanup-apply').hidden=!preview;
            $('dataset-cleanup-apply').disabled=!!unavailable||!preview||!state.job.result.files.length;
            $('dataset-cleanup-plan').hidden=!preview;
        }
        $('dataset-repo').disabled=!!locked;
        for(const id of ['dataset-mode','dataset-category','dataset-key','dataset-key-confirm'])$(id).disabled=!!locked;
        forget.disabled=!!locked||!($('dataset-key').value||$('dataset-key-confirm').value||remembered);
        keyHint.textContent=remembered?(sessionAvailable
            ?'Key remembered for this workspace in this tab, including refreshes. Use Forget key to clear it. Keep a separate copy for decryption.'
            :'Key kept on this page for repeated uploads. Browser session storage is unavailable; refreshing will clear it.')
            :'Enter and confirm your key once to remember it in this tab. Videos always use encryption; scripts and metadata follow the choice above.';
        $('dataset-encryption').hidden=!encrypted&&!videos;
        $('dataset-category').closest('label').hidden=!encrypted;
        $('dataset-public-help').hidden=encrypted;
        $('dataset-encrypted-help').hidden=!encrypted;
        $('dataset-encryption-support').textContent=!state?.encryption_supported
            ?'Restart ComfyUI and reload this workspace to enable encrypted uploads.'
            :!state.encryption_available?'Install requirements-dataset.txt in the ComfyUI Python environment.':'';
        $('dataset-support').hidden=supported&&(!state||state.video_metadata===true);
        if(state?.protected_categories?.length){
            $('dataset-sync-help').textContent+=' Encrypted-only categories (including subfolders): '+state.protected_categories.join(', ')+'. Their clips stay out of public files; combined sync encrypts their scripts and metadata too.';
        }
        $('dataset-auth').textContent=!state?'Checking server login…':!state.available
            ?'Install huggingface_hub in the ComfyUI Python environment.'
            :state.authenticated?'Using the Hugging Face login saved on the server.'
            :'Sign in on the ComfyUI server with hf auth login, or set HF_TOKEN, then refresh status.';
    }
    function show(value) {
        if(state&&(state.job.stage!==value.job.stage||state.job.started_at!==value.job.started_at))errorText='';
        state=value;
        const initial=!initialized;
        if(initial){$('dataset-repo').value=state.repo;if(state.metadata_encrypted??(state.job.encrypted&&!state.job.videos))$('dataset-mode').value='encrypted';initialized=true;}
        const category=$('dataset-category'),selected=category.value;
        category.replaceChildren(new Option('Choose a main category…',''),...(state.categories||[]).map(name=>new Option(name,name)));
        category.value=(state.categories||[]).includes(selected)?selected:initial&&(state.categories||[]).includes(state.metadata_category)?state.metadata_category:'';
        const job=state.job,summary=job.result||job.summary;
        const videoJob=job.videos===true;
        let counts=!summary?'':videoJob
            ?`${summary.checked||0} / ${summary.video_files||0} files checked · ${summary.uploaded||0} uploaded · ${summary.unchanged||0} already on HF${summary.skipped?.length?' · '+summary.skipped.length+' unavailable; retry after fixing':''}`
            :Number.isInteger(summary.metadata_only_videos)
            ?`${summary.videos} videos · ${summary.videos_with_scripts} with scripts · ${summary.metadata_only_videos} metadata only · ${summary.scripts} script files`
            :`${summary.videos} videos · ${summary.variants} variants · ${summary.scripts} scripts`;
        const scriptResult=job.combined?(job.script_result||summary?.script_result):summary;
        const scriptCounts=Number.isInteger(scriptResult?.uploaded_files)?`${scriptResult.uploaded_files} script/metadata files uploaded · ${scriptResult.unchanged_files||0} unchanged`:'';
        if(scriptCounts)counts=job.combined&&videoJob?`${scriptCounts} · Media: ${counts}`:`${counts} · ${scriptCounts}`;
        const skipped=job.summary?.skip_counts||{},omitted=Object.entries(skipped).map(([why,n])=>`${n} ${why}`).join(' · ');
        const title=job.cleanup?'Cleanup':job.combined?'Sync':videoJob?'Encrypted video upload':job.encrypted?'Encrypted upload':'Upload';
        if(job.cleanup)counts='';
        if(job.stage==='cleanup_ready'&&$('dataset-cleanup-list')){
            const plan=job.result;
            $('dataset-cleanup-summary').textContent=`${plan.public_clips} public clip records · ${plan.media_files} encrypted media files missing locally · ${plan.files.length} published files to remove. ${plan.protected_media?`${plan.protected_media} media files kept because their index ownership could not be verified.`:''}`;
            $('dataset-cleanup-list').replaceChildren(...plan.missing.map(row=>{const li=document.createElement('li');li.textContent=`${row.name} · ${row.kind}${row.media_kind?' · '+row.media_kind:''}${row.categories?.length?' · '+row.categories.join(', '):''}`;return li;}));
        }
        $('dataset-progress').textContent=errorText|| (job.stage==='cleanup_ready'?'Cleanup preview ready. Nothing removed. Review the list under More sync options.'
            :job.stage==='cleaned'?`Cleanup complete · ${job.result.deleted_files} published files removed. Local files unchanged.`
            :job.stage==='building'||job.stage==='scanning'?(job.cleanup?'Comparing the whole library with Hugging Face…':videoJob?`Checking video content · ${job.current||0} / ${summary?.video_files||0} files…`:'Preparing saved scripts and metadata…')
            :job.stage==='encrypting'?(videoJob?`Encrypting file ${job.current} / ${summary?.video_files}…`:'Encrypting new or changed scripts and metadata…')
            :job.stage==='verifying'?(videoJob?`Verifying file ${job.current} / ${summary?.video_files}…`:'Verifying decryption and file checksums…')
            :job.stage==='uploading'?`Uploading to ${job.repo}… ${counts}`
            :job.stage==='complete'?`${title} complete · ${counts}`
            :job.stage==='simulated'?`Simulation complete · ${counts} · Decryption verified. Nothing uploaded; temporary files removed.`
            :job.stage==='error'?`${job.simulate?'Simulation':title} failed · ${job.error||'Refresh status and retry.'}${job.combined&&job.script_result?' Scripts/metadata finished.':''}${videoJob?' Completed batches are kept; retry skips unchanged files.':''}`
            :job.error|| (state.busy?'An upload is running in another Folder workspace.':'Ready to sync new or updated content.'));
        $('dataset-progress').classList.toggle('error',!!errorText||['error','interrupted','empty'].includes(job.stage));
        $('dataset-skipped').textContent=videoJob?(summary?.skipped||[]).map(row=>`${row.name}: ${row.reason}`).join(' · '):omitted?`Scripts not refreshed in this snapshot: ${omitted}`:'';
        if($('dataset-video-progress')){
            const bar=$('dataset-video-progress');bar.hidden=!videoJob||!['encrypting','verifying'].includes(job.stage);
            bar.max=Math.max(1,job.file_total||1);bar.value=job.file_bytes||0;
        }
        const last=state.last_upload,link=$('dataset-result');
        link.hidden=!last;
        if(last){
            const previous=job.stage!=='complete'||job.started_at!==last.started_at;
            link.href=`https://huggingface.co/datasets/${encodeURIComponent(last.repo.split('/')[0])}/${encodeURIComponent(last.repo.split('/')[1])}`;
            link.textContent=`${previous?'Previous successful upload':'Open uploaded dataset'} · ${last.combined?(last.encrypted?'encrypted scripts + encrypted videos':'public scripts + encrypted videos'):last.videos?'encrypted videos':last.encrypted?'encrypted':'unencrypted'} · ${last.repo} · ${new Date(last.finished_at).toLocaleString()}${last.result?.bundle?' · '+last.result.bundle:''}${last.result?.commit?' · commit '+last.result.commit.slice(0,8):''}`;
        }
        const indexJob=job.stage==='cleaned'&&job.result?.video_index?job:last;
        const indexLink=$('dataset-video-index'),index=indexJob?.result?.video_index;
        const scriptLink=$('dataset-script-bundle'),script=last?.combined?last.script_result:last?.videos?null:last?.result;
        if(scriptLink){
            scriptLink.hidden=!/^bundles\/[a-f0-9]{32}\.s3fenc$/.test(script?.bundle||'')||!script?.commit;
            if(!scriptLink.hidden)scriptLink.href=`${link.href}/resolve/${encodeURIComponent(script.commit)}/${script.bundle}?download=true`;
        }
        if(indexLink){
            indexLink.hidden=!(indexJob?.videos||indexJob?.cleanup)||!/^bundles\/[a-f0-9]{32}\.s3fenc$/.test(index||'')||!indexJob?.result?.commit;
            if(!indexLink.hidden)indexLink.href=`https://huggingface.co/datasets/${indexJob.repo.split('/').map(encodeURIComponent).join('/')}/resolve/${encodeURIComponent(indexJob.result.commit)}/${index}?download=true`;
        }
        render();
    }
    async function poll() {
        if(!supported||polling||busy)return;polling=true;const requestGeneration=generation;
        try{const value=await request('dataset_status');if(!busy&&requestGeneration===generation)show(value);}
        catch(error){$('dataset-progress').textContent=error.message;$('dataset-progress').classList.add('error');}
        finally{polling=false;}
    }
    $('dataset-repo').oninput=render;
    $('dataset-mode').onchange=render;
    $('dataset-category').onchange=render;
    $('dataset-key').oninput=rememberKey;
    $('dataset-key-confirm').oninput=rememberKey;
    forget.onclick=()=>{$('dataset-key').value='';$('dataset-key-confirm').value='';rememberKey();};
    $('dataset-refresh').onclick=()=>{errorText='';void poll();};
    if($('dataset-more'))$('dataset-more').onclick=()=>{
        const panel=$('dataset-extra-actions');panel.hidden=!panel.hidden;$('dataset-more').setAttribute('aria-expanded',String(!panel.hidden));
    };
    async function start(simulate=false,videos=false){
        if(busy||state?.busy)return;
        const encrypted=videos||$('dataset-mode').value==='encrypted';
        const combined=state?.combined_uploads===true&&!simulate&&!videos;
        if($(videos?(simulate?'dataset-video-simulate':'dataset-video-upload'):(simulate?'dataset-simulate':'dataset-upload')).disabled)return;
        busy=true;generation++;errorText='';render();
        try{
            // Simulation uses the saved snapshot without saving current editor changes.
            if(!simulate&&!videos)await saveEdits();
            // Also preserve approvals on a server still running the previous uploader.
            const body={repo:$('dataset-repo').value.trim(),use_folder_approval:true};
            if(encrypted)Object.assign(body,{encrypted:true,encryption_key:$('dataset-key').value,simulate,...(videos?{videos:true}:{category:$('dataset-category').value})});
            if(combined)Object.assign(body,{include_videos:true,encryption_key:$('dataset-key').value});
            show(await request('dataset_upload',body));
        }catch(error){errorText=error.message;$('dataset-progress').textContent=errorText;$('dataset-progress').classList.add('error');}
        finally{busy=false;render();}
    }
    async function cleanup(apply=false){
        if($(apply?'dataset-cleanup-apply':'dataset-cleanup-preview').disabled)return;
        const token=apply?state?.job.result?.token:undefined;
        busy=true;generation++;errorText='';render();
        try{
            show(await request('dataset_upload',{repo:$('dataset-repo').value.trim(),encryption_key:$('dataset-key').value,
                cleanup:apply?'apply':'preview',...(apply?{cleanup_token:token}:{})}));
        }catch(error){errorText=error.message;$('dataset-progress').textContent=errorText;$('dataset-progress').classList.add('error');}
        finally{busy=false;render();}
    }
    if($('dataset-cleanup-preview'))$('dataset-cleanup-preview').onclick=()=>void cleanup();
    if($('dataset-cleanup-apply'))$('dataset-cleanup-apply').onclick=()=>void cleanup(true);
    $('dataset-upload').onclick=()=>void start();
    $('dataset-simulate').onclick=()=>void start(true);
    if($('dataset-video-upload'))$('dataset-video-upload').onclick=()=>void start(false,true);
    if($('dataset-video-simulate'))$('dataset-video-simulate').onclick=()=>void start(true,true);
    setInterval(()=>void poll(),3000);
    return {render(value,blocked){parentBusy=blocked;const first=!supported&&value;supported=value;render();if(first)void poll();}};
}
