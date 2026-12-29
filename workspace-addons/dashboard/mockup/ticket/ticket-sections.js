/* Ticket sections and the shared file-viewer pattern, using this ticket's evidence. */
(() => {
  const page = location.pathname.split('/').pop();
  const kind = page.includes('opus') ? 'review' : page.replace('ticket-', '').replace('.html', '');
  const files = {
    review: {name:'Survey results', meta:'Page · 12:26 today', path:'assets/survey-results.html', tasks:[1]},
    working: {name:'Newsletter plan', meta:'Markdown · 12:26 today', path:'assets/newsletter-plan.md', tasks:[0,1]},
    change: {name:'New price list', meta:'Table · 12:26 today · Before your request', path:'assets/price-list.csv', tasks:[0,1]}
  };
  const notes = {
    review:['112 of 112 answers read · reported by the helper.', 'The one-page summary was finished at 12:26. Check the page before accepting.'],
    working:['The plan lists three stories: new opening hours, the spring workshop and a customer spotlight.', 'The short intro task was completed at 12:26. No separate note was attached.', "Won't do: we have no new photos this month.", 'No evidence yet. The test mail task is unfinished; the helper stopped before finishing.'],
    change:['The table compares old and new prices for three items.', 'The shared sheet was updated at 12:26, before the shipping-cost request.', 'You asked: “Please also add the shipping costs to the list.” Received at 12:28; no result yet.'],
    copy:['The sign was printed and hung by the door at 12:32.'],
    done:['Completion note: the page now says Sunday 9:00 – 13:00.']
  };
  // W-030 / O-09 (owner, 28 Nov): the files beside the one that shows itself are rows: a data file and the presentation itself
  const extra = {review:[{name:'survey-answers.json', kind:'Code', size:'4 KB', when:'12:25'}, {name:'survey-deck.pptx', kind:'Presentation', size:'48 KB', when:'12:26'},
    // ORCH-5860: a file another workspace sent has its own group and names who sent it, it is no result of the helper
    {name:'regions.csv', kind:'Table', size:'1 KB', when:'12:24', tag:'From another workspace', who:'Fernscout'}],
    // ORCH-3461 (owner picked A, 8 Dec): a sub-ticket's file shows on its parent in the same groups, with a From link to it
    working:[{name:'workshop-story.md', kind:'Note', size:'3 KB', when:'11:40', from:'NEWS-14 Write the workshop story'}]};
  let previewContent, taskNames = [];
  const el = (tag, cls, text) => {const n=document.createElement(tag); if(cls)n.className=cls;if(text)n.textContent=text;return n;};
  const fileButton = () => {const b=el('button','btn outline sm','Preview '+files[kind].name);b.type='button';b.dataset.ticketPreview='';return b;};
  window.ticketRefresh = function(mode) {
    const root=document.querySelector('#ticket-loaded, #ticket');
    if(!root || root.querySelector('.ticket-tabs')) return;
    const header=root.querySelector('.ticket-heading, .t-head');
    let overview=root.querySelector('#story-loaded');
    if(!overview){overview=el('div','story');header.after(overview);while(overview.nextElementSibling)overview.append(overview.nextElementSibling);}
    overview.id='ticket-overview';
    // Keep the original state handler's lookup intact on the standard pages.
    if(root.id==='ticket-loaded')overview.id='story-loaded';
    const empty=mode==='empty';
    const rows=[...overview.querySelectorAll('.task-row, .task, .current-task')];
    taskNames=rows.map(r=>{const title=(r.querySelector('.task-title, .grow, .title, h3')||r).cloneNode(true);title.querySelectorAll('.task-note, .task-detail').forEach(n=>n.remove());return title.textContent.trim();});
    previewContent=overview.querySelector('.preview-body, .frame-box')?.cloneNode(true);
    previewContent?.querySelectorAll('a, .skeleton').forEach(n=>n.remove());
    const activity=overview.querySelector('.activity-list, #activity');
    const extraActivity=overview.querySelector('.more-activity, .more-history');
    const activityCount=(activity?.children.length||0)+(extraActivity?[...extraActivity.querySelectorAll('p.meta')].filter(p=>/·/.test(p.textContent)).length:0);
    const mine=kind==='change'&&!empty?1:0;  // the change page has a file you attached
    const tabs=el('nav','ticket-tabs');tabs.setAttribute('role','tablist');tabs.setAttribute('aria-label','Ticket sections');header.after(tabs);
    const panels={Overview:overview};
    // O-07 improved (owner, 28 Nov: "the ticket history like a chat is not there anymore"): the Conversation,
    // its own tab beside Overview.
    for(const name of ['Conversation','Tasks','Files','Activity']) {
      const panel=el('section','ticket-tab-panel stack');panel.id='ticket-'+name.toLowerCase();panel.hidden=true;overview.after(panel);panels[name]=panel;
    }
    const more=empty?[]:(extra[kind]||[]);
    const counts={Conversation:empty?0:activityCount,Tasks:empty?0:rows.length,Files:empty?0:(files[kind]?1:0)+mine+more.length,Activity:empty?0:activityCount};
    Object.entries(panels).forEach(([name,panel],i)=>{
      const b=el('button','btn ghost',name+(name==='Overview'?'':' '+counts[name]));b.type='button';b.id='tab-'+name.toLowerCase();b.dataset.ticketTab=panel.id;b.setAttribute('role','tab');b.setAttribute('aria-controls',panel.id);b.setAttribute('aria-selected',String(i===0));b.tabIndex=i===0?0:-1;tabs.append(b);
      panel.setAttribute('role','tabpanel');panel.setAttribute('aria-labelledby',b.id);panel.tabIndex=0;
    });
    // Draft E (ORCH-778): one head line (one step per task, count, Add a task), then each task with what came out.
    const state=r=>r.classList.contains('current-task')?'doing':r.querySelector('.task-mark, .tick')?.textContent.trim()==='✓'?'done':/Won't do|Skipped|photos from the shop/.test(r.textContent)?'skipped':'';
    const states=empty?[]:rows.map(state), doneN=states.filter(x=>x==='done').length,skipN=states.filter(x=>x==='skipped').length;
    const head=el('div','tab-head');
    if(states.length){const bar=el('div','progress-steps');bar.setAttribute('role','progressbar');bar.setAttribute('aria-label','Tasks done');bar.setAttribute('aria-valuemin','0');bar.setAttribute('aria-valuemax',String(states.length-skipN));bar.setAttribute('aria-valuenow',String(doneN));states.forEach(x=>bar.append(el('span',x)));head.append(bar);}
    head.append(el('strong','',states.length?doneN+' of '+(states.length-skipN)+' tasks done':'No tasks yet.'));if(skipN)head.append(el('span','meta',skipN+" won't do"));
    const addBtn=el('button','btn ghost sm','+ Add a task');addBtn.type='button';
    const addForm=el('form','row add-task');addForm.hidden=!!states.length||kind==='done';const addIn=el('input','input');addIn.placeholder='New task';addIn.setAttribute('aria-label','Add a task');const addGo=el('button','btn outline sm','Add');addForm.append(addIn,addGo);addForm.onsubmit=e=>e.preventDefault();
    addBtn.onclick=()=>{addForm.hidden=false;addIn.focus();};
    // O-12 improved (owner, 28 Nov): no "+ Add a task" button; the one field to add a task waits under the list
    addForm.hidden=kind==='done';addIn.placeholder='Add a task · Enter';
    if(states.length&&kind!=='done'){const hint=el('span','meta task-hint','Drag a task to move it · click its text to change it');head.append(hint);}
    panels.Tasks.append(head);
    // O-12 (owner, 28 Nov): the one compact task list lives here: a mark, the title, one grey line of evidence, the state word.
    // O-12 improved: one line per task: grip (drag), the tick (its state) at the left, the title (a click edits it in
    // place), one grey snippet, a word only for Working, and a quiet … (Edit, Move up / down, Won't do / Open again, Remove)
    if(states.length){const list=el('ol','task-list tasks-list');rows.forEach((row,i)=>{
      const r=el('li','task-row'+(states[i]==='skipped'?' skipped':''));r.draggable=kind!=='done';r.dataset.dragRow='';
      const grip=el('span','menu-grip','⋮⋮');grip.setAttribute('aria-hidden','true');
      const tick=el('button','task-check'+(states[i]==='done'?' on':''),states[i]==='done'?'✓':states[i]==='skipped'?'–':'');tick.type='button';
      const line=el('div','grow task-line');const title=el('button','task-title task-title-btn'+(states[i]==='skipped'?' task-wont':''),taskNames[i]);title.type='button';
      title.onclick=()=>{const box=el('input','input task-edit');box.value=taskNames[i];box.onkeydown=e=>{if(e.key==='Enter'||e.key==='Escape'){if(e.key==='Enter')title.textContent=box.value;box.replaceWith(title);}};title.replaceWith(box);box.focus();box.select();};
      line.append(title);
      const snippet=states[i]==='done'?((notes[kind]?.[i]||'').replace(/^No evidence yet.*$/,'')||'12:26 · Helper'):states[i]==='doing'?'The helper is on it.':states[i]==='skipped'?(notes[kind]?.[i]||"Won't do."):'';
      if(snippet)line.append(el('p','meta task-snippet',snippet));
      if(states[i]==='done'&&files[kind]?.tasks.includes(i))line.append(fileButton());
      const menu=el('details','menu menu-layer task-menu'),sum=el('summary','btn ghost icon xs','…');sum.setAttribute('aria-label','More for '+taskNames[i]);
      const pop=el('div','menu-pop');pop.setAttribute('role','menu');['Edit',...(i>0?['Move up']:[]),...(i<rows.length-1?['Move down']:[]),states[i]==='done'||states[i]==='skipped'?'Open again':"Won't do…",'Remove'].forEach(w=>{const b=el('button','menu-item',w);b.type='button';b.setAttribute('role','menuitem');pop.append(b);});
      menu.append(sum,pop);
      // ORCH-3942: Won't do… asks its reason in place, with its own Won't do button (a phone often has no Enter)
      const wontAsk=()=>{const box=el('input','input task-edit grow');box.placeholder="Why not? (optional) · Enter: Won't do · Esc: back";box.maxLength=200;
        const go=el('button','btn outline sm',"Won't do");go.type='button';const pair=el('div','row grow');pair.append(box,go);const back=()=>{pair.replaceWith(title);menu.hidden=false;};
        go.onclick=back;box.onkeydown=e=>{if(e.key==='Enter'||e.key==='Escape')back();};title.replaceWith(pair);menu.hidden=true;menu.open=false;box.focus();};
      pop.querySelectorAll('.menu-item').forEach(b=>{if(b.textContent==="Won't do…")b.onclick=wontAsk;});
      if(new URLSearchParams(location.search).get('task')==='wont'&&states[i]!=='done'&&states[i]!=='skipped'&&!list.querySelector('.task-edit'))setTimeout(wontAsk,0);
      r.append(grip,tick,line);if(states[i]==='doing')r.append(el('span','meta task-word','Working'));if(kind!=='done')r.append(menu);list.append(r);});
      panels.Tasks.append(list);}
    panels.Tasks.append(addForm);
    // Draft E: All / Helper / You with counts when both kinds are there (the change page has a file you attached).
    const helperFiles=counts.Files-mine;
    if(helperFiles&&mine){const seg=el('div','segmented');seg.setAttribute('role','group');seg.setAttribute('aria-label','Who added it');
      [['All',counts.Files],['Helper',helperFiles],['You',mine]].forEach(([w,n],j)=>{const b=el('button','btn',w+' ');b.type='button';b.setAttribute('aria-pressed',String(j===0));b.append(el('span','seg-count',String(n)));b.onclick=()=>{seg.querySelectorAll('button').forEach(x=>x.setAttribute('aria-pressed',String(x===b)));panels.Files.querySelectorAll('[data-who]').forEach(c=>c.hidden=w!=='All'&&c.dataset.who!==w);};seg.append(b);});
      const fh=el('div','tab-head');fh.append(seg);panels.Files.append(fh);}
    // O-10 (owner chose B, 28 Nov): a compact list like a file explorer (the master's file list): name with tags, kind,
    // size, date; the column heads sort; a click on a row opens the file viewer. No tiles, no preview pane.
    if(helperFiles){const f=files[kind];
      const listed=[{name:f.name,kind:f.meta.split(' · ')[0],size:'12 KB',when:'12:26',tag:f.tasks.length?'Evidence for task '+(f.tasks[f.tasks.length-1]+1):'Result',who:'Helper',opens:true},
        ...more.map(x=>({tag:'Result',who:'Helper',...x})),...(mine?[{name:'Shipping costs.png',kind:'Picture',size:'210 KB',when:'12:28',tag:'Added by you',who:'You'}]:[])];
      // O-10 improved (owner, 28 Nov): grouped like an explorer (Result, Evidence for tasks, Added by you), who added each
      // file and from which helper run, and a List / Big preview switch (?files=preview opens the big preview here)
      const mid=el('div','files-mid'),head=el('div','files-head'),rowsBox=el('div','files-list');
      const group=x=>x.tag==='Result'?'Result':['Added by you','From another workspace'].includes(x.tag)?x.tag:'Evidence for tasks';
      const draw=()=>{const out=[];['Result','Evidence for tasks','Added by you','From another workspace'].forEach(g=>{const inG=listed.filter(x=>group(x)===g);if(!inG.length)return;const gh=el('h3','files-group-h',g);gh.append(el('span','meta',String(inG.length)));out.push(gh);
        inG.forEach(x=>{const r=el('div','files-row');r.setAttribute('role','button');r.tabIndex=0;r.dataset.who=x.who;if(x.opens)r.dataset.ticketPreview='';
        const nm=el('div','files-name'),title=el('span','',x.name);title.append(el('span','tag',x.tag));const src=x.from?el('span','sub'):null;if(src){const a=el('a','files-from','From '+x.from+' ›');a.href='#';a.onclick=e=>e.stopPropagation();src.append(a);}
        nm.append(el('span','','▫'),title,...(src?[src]:[]),el('span','sub',x.who==='You'?'You added it':x.who==='Helper'?'Helper run of today 12:20':'Sent by '+x.who),el('span','sub phone',[x.kind,x.size,x.when,x.who].join(' · ')));
        r.append(nm,el('span','kindcol cut',x.kind),el('span','num',x.size),el('span','cut',x.when),el('span','cut',x.who));
        r.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();r.click();}};out.push(r);});});rowsBox.replaceChildren(...out);};
      let sorted='changed',dir=-1;
      [['name','Name',''],['kind','Kind','kindcol'],['size','Size',''],['changed','Changed',''],['by','Added by','']].forEach(([key,label,cls])=>{const b=el('button',cls,label);b.type='button';b.setAttribute('aria-sort',key===sorted?'descending':'none');b.setAttribute('aria-label','Sort by '+label.toLowerCase());const c=el('span','chev');c.setAttribute('aria-hidden','true');b.append(c);
        b.onclick=()=>{dir=sorted===key?-dir:(key==='changed'||key==='size'?-1:1);sorted=key;const val=x=>key==='name'?x.name:key==='kind'?x.kind:key==='size'?parseInt(x.size,10):x.when;listed.sort((a,z)=>dir*(val(a)>val(z)?1:val(a)<val(z)?-1:0));head.querySelectorAll('button').forEach(o=>o.setAttribute('aria-sort',o===b?(dir>0?'ascending':'descending'):'none'));draw();};head.append(b);});
      draw();
      const sw=el('div','segmented');sw.setAttribute('role','group');sw.setAttribute('aria-label','View');
      const big=new URLSearchParams(location.search).get('files')==='preview';
      [['List',!big],['Big preview',big]].forEach(([w,on])=>{const b=el('button','btn',w);b.type='button';b.setAttribute('aria-pressed',String(on));b.onclick=()=>{const u=new URL(location.href);if(w==='List')u.searchParams.delete('files');else u.searchParams.set('files','preview');location.href=u.toString();};sw.append(b);});
      const top=el('div','tab-head');top.append(sw);panels.Files.append(top);
      if(big){const pair=el('div','files files-pair');mid.append(rowsBox);const pv=el('section','files-preview'),ph=el('div','files-preview-h');ph.append(el('h3','',listed[0].name),el('span','tag',listed[0].tag));
        const stage=el('div','fv-stage fv-inline');if(previewContent)stage.append(previewContent.cloneNode(true));else stage.append(el('p','meta','A preview of the picked file shows here.'));
        const acts=el('div','files-acts');['Open big','Download','Copy link'].forEach((w,j)=>{const b=el('button','btn '+(j?'ghost':'outline')+' sm',w);b.type='button';if(!j)b.dataset.ticketPreview='';acts.append(b);});
        const facts=el('dl','split-facts');[['Kind',listed[0].kind],['Size',listed[0].size],['Changed','today '+listed[0].when],['Added by',listed[0].who],['Helper run','today 12:20']].forEach(([k,v])=>{const d=el('div');d.append(el('dt','',k),el('dd','',v));facts.append(d);});
        pv.append(ph,stage,acts,facts);pair.append(mid,pv);panels.Files.append(pair);}
      else{mid.append(head,rowsBox);panels.Files.append(mid);}
    }else panels.Files.append(el('p','muted','No files attached yet. Files your helper attaches appear here.'));
    // Draft E: the master segmented filter with counts; a Phone tag on what came from the phone.
    if(!empty && activity){const list=activity.cloneNode(true);if(extraActivity)list.append(...[...extraActivity.querySelectorAll('p.meta')].filter(p=>/·/.test(p.textContent)).map(p=>{const d=el('div');const [t,...rest]=p.textContent.split(' · ');d.append(el('time','',t),el('span','',rest.join(' · ')));return d;}));list.removeAttribute('id');
      const who=d=>/^(You|Anna|Ben)\b/.test(d.textContent.replace(/^\s*\d+:\d+\s*/,''))?'People':/^Helper\b/.test(d.textContent.replace(/^\s*\d+:\d+\s*/,''))?'Helper':'';
      const items=[...list.children];items.forEach(d=>{d.dataset.who=who(d);if(/phone/i.test(d.textContent)){const tag=el('span','tag','Phone');d.querySelector('span')?.append(' ',tag);}});
      const seg=el('div','segmented');seg.setAttribute('role','group');seg.setAttribute('aria-label','Show');
      ['All','People','Helper'].forEach((w,j)=>{const n=items.filter(d=>w==='All'||d.dataset.who===w).length;const b=el('button','btn',w+' ');b.type='button';b.setAttribute('aria-pressed',String(j===0));b.append(el('span','seg-count',String(n)));b.onclick=()=>{seg.querySelectorAll('button').forEach(x=>x.setAttribute('aria-pressed',String(x===b)));items.forEach(d=>d.hidden=w!=='All'&&d.dataset.who!==w);};seg.append(b);});
      const ah=el('div','tab-head');ah.append(seg);panels.Activity.append(ah,list);}else panels.Activity.append(el('p','muted','No activity yet.'));
    // The conversation: the same events read as a chat, oldest at the top and newest at the bottom, in its own area that
    // scrolls; a person's message on the right (.history-msg.mine), the helper's messages and the events on the left.
    const convBox=el('div','history-list history-scroll fill');convBox.setAttribute('role','log');convBox.tabIndex=0;convBox.setAttribute('aria-label','Conversation, newest at the bottom');
    if(!empty&&activity){const day=el('section','history-day');day.append(el('h3','history-day-h','Today'));
      const lines=[...activity.children].map(d=>d.textContent.replace(/\s+/g,' ').trim()).filter(Boolean).reverse();
      lines.forEach(line=>{const m=/^(\d+:\d+)\s*(.*)$/.exec(line)||[null,'',line],text=m[2],who=/^(You|Anna|Ben)\b/.test(text)?'person':/^Helper\b/.test(text)?'helper':'';
        // ORCH-5126: what another workspace sent to this ticket is its message, with a Workspace tag ("<name>: <words>")
        const peer=/^(Fernscout): (.*)$/.exec(text);
        if(peer){const a=el('article','history-msg');const hd=el('div','history-msg-h');hd.append(el('b','',peer[1]),el('span','tag','Workspace'),el('span','grow'),el('time','meta',m[1]));a.append(hd,el('p','',peer[2]));day.append(a);}
        else if(who){const a=el('article','history-msg'+(who==='person'?' mine':''));const hd=el('div','history-msg-h');hd.append(el('b','',text.split(/\s/)[0]),el('span','grow'),el('time','meta',m[1]));a.append(hd,el('p','',text.replace(/^\S+\s*/,'')));day.append(a);}
        else{const ev=el('div','history-event'),ln=el('div','history-event-line');const dot=el('span','history-dot');dot.setAttribute('aria-hidden','true');ln.append(dot,el('p','grow',text),el('time','meta',m[1]));ev.append(ln);day.append(ev);}});
      convBox.append(day);}else convBox.append(el('p','muted','Nothing said or done on this ticket yet.'));
    const convFoot=el('div','history-foot');convFoot.append(el('span','meta','Newest at the bottom.'));const write=el('a','btn ghost sm','Write in Ticket chat');write.href='#chat';convFoot.append(write);
    const convWrap=el('section','stack conversation');
    convWrap.append(convBox,convFoot);
    panels.Conversation.append(convWrap);
    requestAnimationFrame(()=>{convBox.scrollTop=convBox.scrollHeight;});
    // O-07 (owner chose A, 28 Nov): the Overview is one compact screen. The task list and the history are harvested
    // above for their tabs; here they become one tasks line and the last three events with one button to Activity.
    const jump=(label,tab)=>{const b=el('button','btn ghost sm',label);b.type='button';b.onclick=()=>document.getElementById('tab-'+tab).click();return b;};
    const taskBox=rows[0]?.closest('.story-section, .progress-card, section');
    if(taskBox&&!empty){const line=el('div','tab-head');const bar=el('div','progress-steps');bar.setAttribute('role','progressbar');bar.setAttribute('aria-label','Tasks done');bar.setAttribute('aria-valuemin','0');bar.setAttribute('aria-valuemax',String(states.length-skipN));bar.setAttribute('aria-valuenow',String(doneN));states.forEach(x=>bar.append(el('span',x)));
      const open=states.length-skipN;line.append(bar,el('strong','',doneN+' of '+open+(open===1?' task done':' tasks done')));if(skipN)line.append(el('span','meta',skipN+" won't do"));
      const now=states.indexOf('doing');if(now>=0)line.append(el('span','meta','The helper is on: '+taskNames[now]));
      line.append(jump('Open tasks','tasks'));taskBox.replaceWith(line);}
    // re-check 28 Nov: under a result that waits for review there is no Latest (it only repeated the result); the page fits one screen
    if(activity&&!empty&&kind==='review'&&!document.body.hasAttribute('data-snapshot')){(activity.closest('.story-section, section')||activity).remove();extraActivity?.remove();}
    else if(activity&&!empty){const box=activity.closest('.story-section, section')||activity;const head=box.querySelector('.section-head');
      [...activity.children].slice(3).forEach(n=>n.remove());extraActivity?.remove();
      // improved 28 Nov: the last three (newest at the bottom) and one clear button to the Conversation
      [...activity.children].reverse().forEach(n=>activity.append(n));
      if(head){head.replaceChildren(el('h2','','Latest'));const b=jump('Open the conversation','conversation');b.className='btn outline sm';head.append(b);}}
    // All entry points use the same viewer and the actual ticket file.
    overview.querySelectorAll('a[href="../previews/viewer.html"], .preview-expand, a[href="#open"]').forEach(a=>{a.dataset.ticketPreview='';a.href=files[kind]?.path||'#';});
    overview.querySelectorAll('a[href="#download"]').forEach(a=>{a.href=files[kind].path;a.download='';});
    overview.querySelectorAll('[data-copy]').forEach(b=>b.dataset.copy=files[kind]?.path||'');
  };
  const dialog=el('dialog','ticket-file-viewer');dialog.setAttribute('aria-labelledby','ticket-viewer-title');
  dialog.innerHTML='<header class="ticket-viewer-header"><div><h2 id="ticket-viewer-title"></h2><p class="meta" id="ticket-viewer-meta"></p></div><button class="btn outline sm" data-close-viewer autofocus>× Close <kbd>Esc</kbd></button></header><div class="ticket-viewer-actions"><a class="btn outline sm" data-original target="_blank" rel="noopener">Open in new tab ↗</a><a class="btn ghost sm" data-download download>Download</a><button class="btn ghost sm" data-viewer-copy>Copy link</button><span role="status" data-copy-status></span></div><div class="ticket-viewer-stage"></div>';
  document.body.append(dialog);let opener;
  dialog.querySelector('[data-close-viewer]').onclick=()=>dialog.close();
  document.addEventListener('click',async e=>{
    const tab=e.target.closest('[data-ticket-tab]');
    if(tab){const root=tab.closest('#ticket-loaded, #ticket');root.querySelectorAll('[data-ticket-tab]').forEach(b=>{const selected=b===tab;b.setAttribute('aria-selected',selected);b.tabIndex=selected?0:-1;document.getElementById(b.dataset.ticketTab).hidden=!selected||(b.textContent==='Overview'&&new URLSearchParams(location.search).get('state')==='empty'&&!!root.querySelector('#story-empty'));});const empty=root.querySelector('#story-empty');if(empty)empty.hidden=tab.textContent!=='Overview'||new URLSearchParams(location.search).get('state')!=='empty';return;}
    const trigger=e.target.closest('[data-ticket-preview]');
    if(trigger){e.preventDefault();opener=trigger;const f=files[kind];dialog.querySelector('h2').textContent=f.name;dialog.querySelector('#ticket-viewer-meta').textContent=f.meta;dialog.querySelector('[data-original]').href=f.path;dialog.querySelector('[data-download]').href=f.path;dialog.querySelector('[data-copy-status]').textContent='';const stage=dialog.querySelector('.ticket-viewer-stage');stage.replaceChildren();if(kind==='review'){const frame=el('iframe');frame.title=f.name;frame.setAttribute('sandbox','allow-same-origin');frame.src=f.path;frame.addEventListener('load',()=>frame.contentDocument?.addEventListener('keydown',event=>{if(event.key==='Escape')dialog.close();}));stage.append(frame);}else if(previewContent)stage.append(previewContent.cloneNode(true));dialog.showModal();}
    if(e.target.closest('[data-viewer-copy]')){const status=dialog.querySelector('[data-copy-status]');try{await navigator.clipboard.writeText(new URL(files[kind].path,location.href).href);status.textContent='Link copied';}catch{status.textContent='Copy this link: '+new URL(files[kind].path,location.href).href;}}
  });

  window.ticketRefresh(new URLSearchParams(location.search).get('state')||'loaded');
  if(new URLSearchParams(location.search).get('task')==='wont')document.getElementById('tab-tasks')?.click();  // ORCH-3942 pictures

  // O-11: the same grouped Move to choices as the product. Only this demo's mark changes.
  const statePill = document.querySelector('.strip-kicker .pill');
  if (statePill) {
    const menu = el('details', 'menu ticket-pill-menu'), summary = el('summary', statePill.className, statePill.textContent);
    summary.setAttribute('aria-label', 'Move this ticket'); summary.setAttribute('aria-haspopup', 'menu');
    const pop = el('div', 'menu-pop'); pop.setAttribute('role', 'menu'); pop.setAttribute('aria-label', 'Move to');
    const choices = [['open','Backlog','idle'], ['ready','To do','idle'], ['active','Working','working'], ['blocked','Waiting','idle','Asks when and why'], ['review','Review','needs'], ['done','Done','ok'], ['dropped',"Won't do",'idle'], ['superseded','Superseded','idle','Asks which ticket replaces it']];
    let current = choices.find(c => c[1] === statePill.textContent.trim())?.[0] || 'active';
    function drawMove() {
      pop.replaceChildren();
      for (const [label, rows] of [['Open', choices.slice(0,5)], ['Closing', choices.slice(5)]]) {
        const group = el('div'); group.setAttribute('role','group'); group.setAttribute('aria-label',label); group.append(el('p','eyebrow',label));
        rows.forEach(([id, word, tone, hint]) => {
          const b = el('button','menu-item'); b.type='button'; b.setAttribute('role','menuitemradio'); b.setAttribute('aria-checked',String(id === current)); b.disabled=id === current;
          const dot=el('span','dot '+tone); dot.setAttribute('aria-hidden','true'); b.append(dot,el('span','grow',word));
          if (id === current || hint) b.append(el('span','meta',id === current ? 'Current state ✓' : hint));
          b.onclick=()=>{if(hint){UI.toast(hint+'. Open the running product to complete this change.');return;}current=id;summary.textContent=word;menu.open=false;drawMove();};group.append(b);
        }); pop.append(group);
      }
    }
    statePill.replaceWith(menu);menu.append(summary,pop);drawMove();
  }
  if (new URLSearchParams(location.search).has('missing')) {
    const main=document.querySelector('main'), section=el('section','not-found');
    // ?missing: no such ticket; ?missing=broken: its file cannot be read (ORCH-5108)
    const broken=new URLSearchParams(location.search).get('missing')==='broken';
    section.append(el('h1','',broken?'This ticket can’t be read':'This ticket is not here'));
    if(broken)section.append(el('p','muted','The ticket file .orch/tickets/t_00yr24.json is broken (not valid JSON): fix the JSON by hand, or delete the file to drop the ticket.'));
    const link=el('a','btn primary','Go to Tickets');link.href='../board/list.html';section.append(link);main?.replaceChildren(section);
  }
})();
