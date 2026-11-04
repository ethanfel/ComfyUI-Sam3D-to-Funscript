// A category may point at a soundtrack while the clip identity stays unchanged.
export function matchesCategory(entry, category) {
    return !category || entry.name.startsWith(category+'/') || (entry.category_paths||[]).some(path=>path===category||path.startsWith(category+'/')) || (entry.foley_categories||[]).some(take=>
        take.category_paths.some(path=>path===category||path.startsWith(category+'/')));
}

export function categoryChoices(entries) {
    const paths=new Set();
    for(const entry of entries){
        const names=[entry.name.split('/').slice(0,-1).join('/'),...(entry.category_paths||[]),...(entry.foley_categories||[]).flatMap(t=>t.category_paths)];
        for(const name of names){const parts=name.split('/').filter(Boolean);while(parts.length){paths.add(parts.join('/'));parts.pop();}}
    }
    return [...paths].sort();
}

export function categoryPlayback(entry, categories) {
    if(!entry||categories.includes(''))return entry;
    if(categories.some(category=>entry.name.startsWith(category+'/')||(entry.category_paths||[]).some(path=>path===category||path.startsWith(category+'/'))))return entry;
    const matching=(entry.foley_categories||[]).filter(take=>take.category_paths.some(path=>
        categories.some(category=>path===category||path.startsWith(category+'/'))));
    const take=matching.find(t=>t.take===entry.foley)||matching[0];
    return take?{...entry,playback_foley:take.take}:entry;
}

// Keep category suggestions in the page, aligned with their editable destination.
export function categoryPicker(input, source, {allowNew=true}={}) {
    const root=input.parentElement, doc=input.ownerDocument, win=doc.defaultView;
    const toggle=doc.createElement('button'), menu=doc.createElement('div'), list=doc.createElement('div'), count=doc.createElement('div');
    toggle.type='button';toggle.className='category-picker-toggle';toggle.textContent='▾';toggle.tabIndex=-1;
    toggle.setAttribute('aria-label','Show all categories');
    menu.className='category-picker-menu';menu.hidden=true;
    list.id=input.id+'-list';list.setAttribute('role','listbox');list.setAttribute('aria-label','Categories');
    toggle.setAttribute('aria-controls',list.id);toggle.setAttribute('aria-expanded','false');
    count.className='category-picker-count';count.setAttribute('role','status');
    menu.append(list,count);root.append(toggle,menu);
    input.removeAttribute('list');input.setAttribute('role','combobox');input.setAttribute('aria-autocomplete','list');
    input.setAttribute('aria-controls',list.id);input.setAttribute('aria-expanded','false');
    let query='',values=[],active=-1,signature='',positionFrame=0;
    const normalized=value=>value.normalize('NFKD').replace(/\p{M}/gu,'').toLocaleLowerCase().replace(/[_/\-]+/g,' ').trim();
    const leaf=value=>value.split('/').at(-1);
    function position() {
        if(menu.hidden)return;
        const box=input.getBoundingClientRect(),below=win.innerHeight-box.bottom-10,above=box.top-10;
        if(box.bottom<0||box.top>win.innerHeight){close();return;}
        const up=below<Math.min(260,above);
        root.classList.toggle('category-picker-above',up);
        menu.style.maxHeight=Math.max(80,Math.min(340,up?above:below))+'px';
    }
    function mark(index,scroll=false) {
        active=index;
        for(const [i,option] of [...list.children].entries())option.setAttribute('aria-selected',String(i===index));
        const option=list.children[index];
        if(!option){input.removeAttribute('aria-activedescendant');return;}
        input.setAttribute('aria-activedescendant',option.id);
        if(scroll){
            const bounds=menu.getBoundingClientRect(),item=option.getBoundingClientRect();
            if(item.top<bounds.top)menu.scrollTop-=bounds.top-item.top;
            else if(item.bottom>bounds.bottom)menu.scrollTop+=item.bottom-bounds.bottom;
        }
    }
    function refresh() {
        toggle.disabled=input.disabled;
        if(menu.hidden)return;
        if(input.disabled||!input.checkVisibility()){close();return;}
        const names=[...new Set(source())],key=JSON.stringify([query,names]);
        if(key===signature){position();return;}
        signature=key;
        const terms=normalized(query).split(/\s+/).filter(Boolean);
        const score=value=>normalized(leaf(value))===normalized(query)?0:terms.every(term=>normalized(leaf(value)).includes(term))?1:2;
        const matches=names.filter(name=>terms.every(term=>normalized(name).includes(term)))
            .sort((a,b)=>score(a)-score(b)||a.localeCompare(b,undefined,{numeric:true,sensitivity:'base'}));
        const typed=query.trim(),create=allowNew&&!!typed&&!names.some(name=>name===typed);
        values=create?[...matches,typed]:matches;
        list.replaceChildren(...values.map((value,index)=>{
            const option=doc.createElement('div'),title=doc.createElement('strong'),parent=doc.createElement('small');
            option.id=list.id+'-'+index;option.dataset.index=String(index);option.setAttribute('role','option');option.title=value;
            const isNew=create&&index===matches.length;
            title.textContent=isNew?'Use new category':leaf(value);
            parent.textContent=isNew?value:value.includes('/')?value.slice(0,value.lastIndexOf('/')):'Top level';
            if(isNew)option.classList.add('category-picker-new');
            option.append(title,parent);return option;
        }));
        count.textContent=matches.length?`${matches.length} ${terms.length?'matching ':''}${matches.length===1?'category':'categories'}`:typed?'No existing category matches.':allowNew?'No saved categories. Type a new category.':'No existing categories.';
        menu.scrollTop=0;
        mark(query?0:values.indexOf(input.value));position();
        if(active>=0)mark(active,true);
    }
    function open(search='') {
        if(input.disabled)return;
        query=search;signature='';menu.hidden=false;input.setAttribute('aria-expanded','true');toggle.setAttribute('aria-expanded','true');refresh();
    }
    function close() {
        menu.hidden=true;input.setAttribute('aria-expanded','false');toggle.setAttribute('aria-expanded','false');input.removeAttribute('aria-activedescendant');
    }
    function choose(index) {
        if(index<0||index>=values.length)return;
        const value=values[index];input.focus();input.value=value;
        input.dispatchEvent(new win.Event('input',{bubbles:true}));close();
    }
    input.addEventListener('focus',()=>open());
    input.addEventListener('click',()=>{if(menu.hidden)open();});
    input.addEventListener('input',()=>{query=input.value;menu.hidden=false;input.setAttribute('aria-expanded','true');toggle.setAttribute('aria-expanded','true');refresh();});
    input.addEventListener('keydown',event=>{
        if(event.isComposing)return;
        if(['ArrowDown','ArrowUp'].includes(event.key)){
            event.preventDefault();const wasClosed=menu.hidden;if(wasClosed)open();
            if(!values.length){mark(-1);return;}
            const direction=event.key==='ArrowDown'?1:-1;
            mark(active<0?(direction>0?0:values.length-1):wasClosed?active:(active+direction+values.length)%values.length,true);
        }else if(event.key==='Enter'&&!menu.hidden&&active>=0){event.preventDefault();choose(active);}
        else if(event.key==='Escape'&&!menu.hidden){event.preventDefault();event.stopPropagation();close();}
        else if(event.key==='Tab')close();
    });
    toggle.addEventListener('pointerdown',event=>event.preventDefault());
    toggle.addEventListener('click',()=>{const show=menu.hidden;input.focus();if(show)open();else close();});
    menu.addEventListener('pointerdown',event=>event.preventDefault());
    list.addEventListener('pointermove',event=>{const option=event.target.closest('[role=option]');if(option)mark(Number(option.dataset.index));});
    list.addEventListener('click',event=>{const option=event.target.closest('[role=option]');if(option)choose(Number(option.dataset.index));});
    input.addEventListener('blur',close);
    const outside=event=>{if(!root.contains(event.target))close();};
    doc.addEventListener('pointerdown',outside);
    const reposition=()=>{if(!menu.hidden&&!positionFrame)positionFrame=win.requestAnimationFrame(()=>{positionFrame=0;position();});};
    win.addEventListener('resize',reposition);win.addEventListener('scroll',reposition,{capture:true,passive:true});
    return {refresh,close,destroy(){close();doc.removeEventListener('pointerdown',outside);win.removeEventListener('resize',reposition);win.removeEventListener('scroll',reposition,true);if(positionFrame)win.cancelAnimationFrame(positionFrame);}};
}
