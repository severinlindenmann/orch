// Draft ORCH-4055: "Start by itself when another ticket is in Review or Done".
// new-start-when.html?v=a|b|c (where the choice sits on New ticket) and ticket-starts-when.html?s=waiting|other|dropped|foreign.
(()=>{
const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)],P=new URLSearchParams(location.search);
const mk=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!=null)n.textContent=text;return n};
const TICKETS=[
  {key:'ORCH-12',title:'Pricing page for the spring sale',status:'Working'},
  {key:'ORCH-15',title:'Check the supplier price list',status:'Review'},
  {key:'ORCH-18',title:'Translate the catalogue to French',status:'Ready'},
  {key:'ORCH-21',title:'Photos for the new chairs',status:'Waiting'},
  {key:'MKT-7',title:'Spring flyer',status:'Working',ws:'Marketing'},
  {key:'MKT-9',title:'December newsletter',status:'Backlog',ws:'Marketing'}];
const EVENTS={review:'is in Review',done:'is Done'};
const find=k=>TICKETS.find(t=>t.key===k)||TICKETS[0];
let relayOn=P.get('relay')!=='off';
function setURL(k,v){const u=new URL(location.href);if(v==null)u.searchParams.delete(k);else u.searchParams.set(k,v);try{history.replaceState(null,'',u)}catch{}}

/* ---------- New ticket page ---------- */
if(document.body.classList.contains('mk-board-new')){
  const v=['a','b','c'].includes(P.get('v'))?P.get('v'):'a';
  const helper=()=>(document.querySelector('[name=helper]:checked')||{}).value||'Your helper';
  let on=false; // the choice is in use
  const saveBtn=$('#save-btn'),saveLine=$('[data-save-line]');
  const saveText=()=>saveLine.textContent;let savedLine=saveText();

  // variant switch, visible on the page for the owner
  const sw=mk('div','sw-variants');sw.setAttribute('role','group');sw.setAttribute('aria-label','Draft variants');
  sw.append(mk('span','meta','Draft ORCH-4055 · where the choice sits:'));
  [['a','A · In Optional'],['b','B · A third button'],['c','C · Next to Add files']].forEach(([k,l])=>{const a=mk('a','chip'+(k===v?' active':''),l);a.href='?v='+k+(relayOn?'':'&relay=off');if(k===v)a.setAttribute('aria-current','true');sw.append(a)});
  const page=mk('a','chip outline','See the waiting ticket →');page.href='ticket-starts-when.html?s=waiting';sw.append(page);
  $('.new-ticket-sub').after(sw);

  // the block: which ticket, which event, one line what happens
  function block(){
    const b=mk('div','sw-block');b.id='sw-block';
    const head=mk('div','sw-head');head.append(mk('h3','','Start by itself when'));
    if(v==='c'){const rm=mk('button','btn ghost sm','Remove');rm.type='button';rm.onclick=()=>use(false);head.append(rm)}
    if(v!=='a')b.append(head);
    const row=mk('div','sw-row');
    const l1=mk('label','','Ticket'),sel=mk('select','input');sel.id='sw-ticket';
    TICKETS.filter(t=>relayOn||!t.ws).filter(t=>t.status!=='Done').forEach(t=>{const o=mk('option','',t.key+' · '+t.title+(t.ws?' ('+t.ws+')':''));o.value=t.key;sel.append(o)});
    l1.append(sel);
    const l2=mk('label','','When it'),ev=mk('select','input');ev.id='sw-event';
    Object.entries(EVENTS).forEach(([k,t])=>{const o=mk('option','',t);o.value=k;ev.append(o)});
    l2.append(ev);row.append(l1,l2);
    const line=mk('p','meta sw-line');line.setAttribute('role','status');line.id='sw-line';
    b.append(row,line);
    sel.onchange=ev.onchange=say;
    return b}
  function say(){
    const l=$('#sw-line');if(!l)return;const t=find($('#sw-ticket').value),e=$('#sw-event').value,who=helper();
    l.classList.remove('warn');
    if(!t.ws&&(t.status==='Review'&&e==='review')){l.classList.add('warn');l.textContent=t.key+' is already in Review: '+who+' starts as soon as you save.'}
    else if(t.ws){l.textContent=t.ws+' must allow this first; they share only its title and status. Then '+who+' starts when '+t.key+' '+EVENTS[e]+'.'}
    else l.textContent=t.key+' is '+t.status+' now. This ticket waits; '+who+' starts when '+t.key+' '+EVENTS[e]+' and gets its summary and results.';
    if(on){saveBtn.textContent='Save and wait';saveLine.textContent='Nothing starts now. When it starts it may cost money.'}
  }
  function use(yes){
    on=yes;const b=$('#sw-block');if(b)b.hidden=!yes;
    const startCell=$('[data-start-cell]');if(startCell&&document.body.dataset.helper!=='none')startCell.hidden=yes;
    if(yes){$$('#sw-block select').forEach(x=>window.UI?.select?.enhance?.(x));say()}else{saveBtn.textContent='Save ticket';saveLine.textContent=savedLine}
    $('#sw-toggle')?.setAttribute('aria-expanded',String(yes));
    if(v==='a'){$('#sw-check').checked=yes}
    if(v==='c'){$('#sw-toggle').hidden=yes}
    if(v==='b'){$('#sw-toggle').textContent=yes?'Start now instead':'Start after a ticket…';$('#sw-toggle').nextElementSibling.textContent=yes?'Begins at once, without waiting.':'Waits for another ticket, then begins by itself.'}
    setURL('on',yes?'1':null);
  }

  if(v==='a'){ // A: a checkbox in Optional, the pickers open under it
    const lab=mk('label','new-ticket-check'),cb=mk('input');cb.type='checkbox';cb.id='sw-check';
    lab.append(cb,mk('span','','Start by itself'),mk('span','meta','When another ticket is in Review or Done.'));
    const b=block();b.classList.add('stack');b.hidden=true;
    $('#more .new-ticket-side-title').after(lab,b);
    cb.onchange=()=>use(cb.checked);
  }
  if(v==='b'){ // B: a third choice next to Save ticket and Start now
    const cell=mk('div','new-ticket-choice'),btn=mk('button','btn outline new-ticket-save-btn','Start after a ticket…');btn.type='button';btn.id='sw-toggle';btn.setAttribute('aria-expanded','false');btn.setAttribute('aria-controls','sw-block');
    cell.append(btn,mk('p','meta new-ticket-what','Waits for another ticket, then begins by itself.'));
    $('.new-ticket-cancel').before(cell);
    const b=block();b.hidden=true;$('.new-ticket-buttons').after(b);
    btn.onclick=()=>use(!on);
  }
  if(v==='c'){ // C: a button in the row under the text, like Add files
    const btn=mk('button','btn outline sm','＋ Start after a ticket');btn.type='button';btn.id='sw-toggle';btn.setAttribute('aria-expanded','false');btn.setAttribute('aria-controls','sw-block');
    $('#epic-add').after(btn);
    const b=block();b.hidden=true;$('.new-ticket-file-hint').after(b);
    btn.onclick=()=>{use(true);$('#sw-ticket').focus()};
  }
  document.querySelectorAll('[name=helper]').forEach(r=>r.addEventListener('change',()=>{savedLine=saveText();say()}));

  // preview control: other workspaces (only when the private relay is on)
  const pc=$('.preview-controls');if(pc){const rb=mk('button','',relayOn?'Other workspaces: on':'Other workspaces: off');rb.setAttribute('aria-pressed',String(relayOn));rb.onclick=()=>{location.search='?v='+v+(relayOn?'&relay=off':'')};pc.append(rb)}

  if(P.get('on')==='1')use(true);
  if(P.get('ticket')&&$('#sw-ticket')){$('#sw-ticket').value=P.get('ticket');window.UI?.select?.sync?.();say()}

  // Save: in this draft go to the waiting ticket (or to a working ticket without the choice)
  $('#ticket-form').addEventListener('submit',e=>{
    if(!$('#request').value.trim())return; // the page's own check says what is missing
    e.preventDefault();e.stopImmediatePropagation();
    if(!on){location.href='../../ticket/ticket-working.html';return}
    const t=find($('#sw-ticket').value),ev=$('#sw-event').value;
    if(!t.ws&&t.status==='Review'&&ev==='review'){location.href='../../ticket/ticket-working.html';return}
    location.href='ticket-starts-when.html?s='+(t.ws?'foreign':'waiting')+'&ref='+t.key+'&on='+ev;
  },true);
}

/* ---------- Ticket page ---------- */
if(document.body.querySelector('.ticket-page')){
  const s=['waiting','other','dropped','foreign'].includes(P.get('s'))?P.get('s'):'waiting';
  const ref=find(P.get('ref')||(s==='foreign'?'MKT-7':'ORCH-12')),on=EVENTS[P.get('on')]?P.get('on'):'review';
  const me={key:'ORCH-61',title:'Write the sale newsletter with the new prices'};
  const h1=$('.ticket-heading h1'),state=$('.state-line'),story=$('.story');
  const card=mk('section','sw-wait-card');card.setAttribute('aria-label','Start by itself');
  const link=(t)=>{const a=mk('a','',t.key+' · '+t.title+(t.ws?' ('+t.ws+')':''));a.href='?s=other';return a};
  const btn=(t,cls,fn)=>{const b=mk('button','btn sm '+cls,t);b.type='button';b.onclick=fn;return b};
  const actions=mk('div','actions');
  const toast=m=>window.UI?.toast?UI.toast(m):alert(m);

  function heading(key,title,status,line){h1.replaceChildren(mk('span','key',key),document.createTextNode(' '+title));
    const st=state.querySelectorAll('strong, span:not(:first-child)');st.forEach(n=>n.remove());
    state.querySelector('span').after(mk('strong','',status),mk('span','',line));document.title=title+' · orch'}

  if(s==='waiting'||s==='foreign'){
    const ev=EVENTS[on];
    heading(me.key,me.title,'○ Waiting','Starts when '+ref.key+' '+ev);
    const p=mk('p');p.append(document.createTextNode('Claude starts by itself when '),link(ref),document.createTextNode(' '+ev+'. It gets that ticket\'s '+(ref.ws?'title and status.':'summary and results.')));
    card.append(p);
    if(s==='foreign'){card.append(mk('p','meta','Marketing must allow this first. They share only the title and status of MKT-7.'));actions.append(btn('Ask Marketing again','ghost',()=>toast('Asked Marketing again (preview).')))}
    else card.append(mk('p','meta',ref.key+' is '+ref.status+' now.'));
    actions.append(btn('Start now','outline',()=>toast('Claude started (preview).')),btn('Remove the wait','ghost',()=>toast('The wait is removed. The ticket is in Ready (preview).')));
    card.append(actions);
    const prog=$('.story-section .muted');if(prog)prog.textContent='No tasks yet. Claude plans the work when it starts.';
    const act=$('.activity-list span');if(act)act.textContent='Severin saved it to start when '+ref.key+' '+ev+'.';
  }
  if(s==='other'){
    heading('ORCH-12','Pricing page for the spring sale','● Working','Claude is on step 2 of 4');
    
    const p=mk('p');p.append(document.createTextNode('Next: '));const a=mk('a','',me.key+' · '+me.title);a.href='?s=waiting';p.append(a,document.createTextNode(' starts when this is in Review.'));
    card.append(p);
    const prog=$('.story-section .muted');if(prog)prog.textContent='Claude is working on it.';
    const act=$('.activity-list span');if(act)act.textContent='ORCH-61 waits on this ticket.';
  }
  if(s==='dropped'){
    heading(me.key,me.title,'○ Waiting','ORCH-12 was dropped');
    card.classList.add('attn');
    const p=mk('p');p.append(link(ref),document.createTextNode(' was dropped, so this ticket did not start.'));
    card.append(p,mk('p','meta','Start it anyway, or drop it too?'));
    const prog=$('.story-section .muted');if(prog)prog.textContent='No tasks yet. Claude plans the work when it starts.';
    actions.append(btn('Start anyway','outline',()=>toast('Claude started (preview).')),btn('Drop it too','ghost',()=>toast('Dropped (preview).')));
    card.append(actions);
  }
  story?.prepend(card);

  // the copied waiting page is about another ticket: swap its leftover words for this draft's ticket
  const cur=s==='other'?{key:'ORCH-12',title:'Pricing page for the spring sale'}:me;
  const swaps=[['ORCH-9',cur.key],['Order the spring catalogue paper',cur.title],['The paper is ordered',s==='other'?'The sale prices are on the page':'The newsletter is sent with the new prices'],['for Ben','for Severin']];
  function tidy(){
    const w=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);let n;
    while((n=w.nextNode())){let t=n.nodeValue;for(const [a,b] of swaps)if(t.includes(a))t=t.split(a).join(b);if(t!==n.nodeValue)n.nodeValue=t}
    $$('.activity-list > div, .more-activity p').forEach(d=>{if(/Anna moved|Monday|Mon 09:00/.test(d.textContent))d.remove()});
    $$('[data-action=reopen]').forEach(b=>b.hidden=true);
    $$('select option').forEach(o=>{if(o.selected&&o.textContent==='Ben'){const sv=[...o.parentNode.options].find(x=>x.textContent==='Severin');if(sv)sv.selected=true}});
    window.UI?.select?.sync?.();
  }
  tidy();setTimeout(tidy,300);setTimeout(tidy,1200);

  // preview controls: the four states of this draft
  const pc=$('.preview-controls');if(pc){[['waiting','Waiting'],['other','The other ticket'],['dropped','Other was dropped'],['foreign','Other workspace']].forEach(([k,l])=>{const b=mk('button','',l);b.setAttribute('aria-pressed',String(k===s));b.onclick=()=>{location.search='?s='+k};pc.append(b)})}
  const back=mk('a','chip outline','← Back to New ticket (draft)');back.href='new-start-when.html';const wrap=mk('div','sw-variants');wrap.append(mk('span','meta','Draft ORCH-4055'),back);$('.ticket-heading')?.before(wrap);
}
})();
