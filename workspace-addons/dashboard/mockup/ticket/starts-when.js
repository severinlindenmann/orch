// ORCH-4061 (owner picked variant C of draft ORCH-4055): the ticket page of a ticket that starts after another one.
// ticket-starts-when.html?s=waiting|other|dropped, and ?s=byhand|ready while nothing here starts it by itself (ORCH-5105). Product: pages/ticket.js ticketStartWhenCard; looks: kit .wait-card.
// The dropped case is the core's one question (Start anyway / Drop it too) in the question card.
(()=>{
const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)],P=new URLSearchParams(location.search);
if(!document.body.querySelector('.ticket-page'))return;
const mk=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!=null)n.textContent=text;return n};
const TICKETS={'ORCH-12':{key:'ORCH-12',title:'Pricing page for the spring sale',status:'Working'},'ORCH-15':{key:'ORCH-15',title:'Check the supplier price list',status:'Review'},
  'ORCH-18':{key:'ORCH-18',title:'Translate the catalogue to French',status:'To do'},'ORCH-21':{key:'ORCH-21',title:'Photos for the new chairs',status:'Needs you'},
  'ORCH-24':{key:'ORCH-24',title:'Newsletter pictures',status:'Waiting'},  // ORCH-5104: ?ref=ORCH-24, a ticket that itself only waits
  'ORCH-27':{key:'ORCH-27',title:'Old price table',status:"Won't do"}};  // ?ref=ORCH-27, a ticket that was dropped before orch asked about it
const EVENTS={review:'is in Review',done:'is Done'};
const s=['waiting','other','dropped','byhand','ready'].includes(P.get('s'))?P.get('s'):'waiting';
const ref=TICKETS[P.get('ref')]||TICKETS['ORCH-12'],on=EVENTS[P.get('on')]?P.get('on'):'review';
const me={key:'ORCH-61',title:'Write the sale newsletter with the new prices'};
const h1=$('.ticket-heading h1'),state=$('.state-line'),story=$('.story');
const toast=m=>window.UI?.toast?UI.toast(m):alert(m);
const link=(t,href)=>{const a=mk('a','',t.key+' · '+t.title);a.href=href;return a};
const btn=(t,cls,fn)=>{const b=mk('button','btn sm '+cls,t);b.type='button';b.onclick=fn;return b};
function heading(key,title,status,line){h1.replaceChildren(mk('span','key',key),document.createTextNode(' '+title));
  state.querySelectorAll('strong, span:not(:first-child)').forEach(n=>n.remove());
  state.querySelector('span').after(mk('strong','',status),mk('span','',line));document.title=title+' · orch'}
let card=null;
if(s==='waiting'){
  const gone=ref.status==="Won't do";
  heading(me.key,me.title,'○ Waiting',gone?'Waits for '+ref.key+', which was dropped.':'Starts when '+ref.key+' '+EVENTS[on]+'.');
  card=mk('section','wait-card');card.setAttribute('aria-label','Starts by itself');
  const p=mk('p');if(gone)p.append(link(ref,'?s=other'),document.createTextNode(' was dropped. Start this ticket anyway, or remove the wait.'));
  else p.append(document.createTextNode('Claude starts by itself when '),link(ref,'?s=other'),document.createTextNode(' '+EVENTS[on]+'. It gets that ticket’s summary and results.'));
  const actions=mk('div','actions');
  actions.append(btn('Start now','outline',()=>{location.href='ticket-working.html'}),btn('Remove the wait','ghost',()=>{card.remove();heading(me.key,me.title,'○ To do','Not started yet.');toast('The wait is removed. The ticket is in To do.')}));
  card.append(p,mk('p','meta',ref.key+' is '+ref.status+' now.'),actions);
  const prog=$('.story-section .muted');if(prog)prog.textContent='No tasks yet. Claude plans the work when it starts.';
  const act=$('.activity-list span');if(act)act.textContent='Waiting on ticket '+ref.key+': starts when it is '+EVENTS[on].replace(/^is /,'')+'.';
}
if(s==='byhand'||s==='ready'){  // ORCH-5105: no promise when nothing here starts a waiting ticket
  const ready=s==='ready';
  heading(me.key,me.title,'○ Waiting',ready?'Can start now: '+ref.key+' '+EVENTS[on]+'.':'Waits until '+ref.key+' '+EVENTS[on]+'.');
  card=mk('section','wait-card');card.setAttribute('aria-label','Waiting');
  const p=mk('p');
  if(ready)p.textContent='This ticket can start now.';
  else p.append(document.createTextNode('This ticket waits until '),link(ref,'?s=other'),document.createTextNode(' '+EVENTS[on]+'. Then press Start now.'));
  const actions=mk('div','actions');
  actions.append(btn('Start now','outline',()=>{location.href='ticket-working.html'}),btn('Remove the wait','ghost',()=>{card.remove();heading(me.key,me.title,'○ To do','Not started yet.');toast('The wait is removed. The ticket is in To do.')}));
  card.append(p,mk('p','meta',ref.key+' is '+(ready?'Review':ref.status)+' now.'),actions);
  const prog=$('.story-section .muted');if(prog)prog.textContent='No tasks yet. Claude plans the work when it starts.';
  const act=$('.activity-list span');if(act)act.textContent='Waiting on ticket '+ref.key+': can start when it is '+EVENTS[on].replace(/^is /,'')+'.';
}
if(s==='other'){
  heading(ref.key,ref.title,'● Working','Claude is on step 2 of 4');
  card=mk('section','wait-card next');card.setAttribute('aria-label','Next');
  const p=mk('p');p.append(document.createTextNode('Next: '),link(me,'?s=waiting'),document.createTextNode(' starts when this is in Review.'));card.append(p);
  const prog=$('.story-section .muted');if(prog)prog.textContent='Claude is working on it.';
}
if(s==='waiting'&&P.get('away')){  // ORCH-5470 (?s=waiting&away=1): the other ticket is in another workspace: named with it, no link, no status, no summary promised
  const where='ORCH-12 of Marketing',ps=card.querySelectorAll('p');
  heading(me.key,me.title,'○ Waiting','Starts when '+where+' '+EVENTS[on]+'.');
  ps[0].textContent='Claude starts by itself when '+where+' '+EVENTS[on]+'. It gets that ticket’s title and status.';
  ps[1].textContent='That ticket is in Marketing, not in this one. Marketing tells this workspace only when its person allowed it.';
  const act=$('.activity-list span');if(act)act.textContent='Waiting on ticket '+where+': starts when it is '+EVENTS[on].replace(/^is /,'')+'.';
}
if(s==='waiting'&&P.get('line'))heading(me.key,me.title,'○ Waiting','Waits in line for a free helper place.');  // ORCH-5430 (?s=waiting&line=1): started by a person, every helper place taken
if(s==='dropped'){
  heading(me.key,me.title,'! Needs you','Waiting for your answer.');
  card=mk('section','card attention decision');card.setAttribute('aria-label','Your answer');
  card.append(mk('p','eyebrow','Your answer'),mk('h2','',ref.key+' was dropped. Start '+me.key+' anyway, or drop it too?'));
  const q=mk('div','qcontrols'),opts=mk('div','answer-options');
  const opt=(t,fn)=>{const b=mk('button','answer-option');b.type='button';const sp=mk('span');sp.append(mk('strong','',t));b.append(sp);b.onclick=fn;return b};
  opts.append(opt('Start anyway',()=>{location.href='ticket-working.html'}),opt('Drop it too',()=>toast('Dropped.')));
  q.append(opts);card.append(q);
  const prog=$('.story-section .muted');if(prog)prog.textContent='No tasks yet. Claude plans the work when it starts.';
}
if(card)story?.prepend(card);
// the copied waiting page is about another ticket: swap its leftover words for this page's ticket
const cur=s==='other'?ref:me;
const swaps=[['ORCH-9',cur.key],['Order the spring catalogue paper',cur.title],['The paper is ordered',s==='other'?'The sale prices are on the page':'The newsletter is sent with the new prices'],['for Ben','for Severin']];
function tidy(){
  const w=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);let n;
  while((n=w.nextNode())){let t=n.nodeValue;for(const [a,b] of swaps)if(t.includes(a))t=t.split(a).join(b);if(t!==n.nodeValue)n.nodeValue=t}
  $$('.activity-list > div, .more-activity p').forEach(d=>{if(/Anna moved|Monday|Mon 09:00/.test(d.textContent))d.remove()});
  $$('[data-action=reopen]').forEach(b=>b.hidden=true);
  window.UI?.select?.sync?.();
}
tidy();setTimeout(tidy,300);
const pc=$('.preview-controls');if(pc){[['waiting','Waiting'],['other','The other ticket'],['dropped','Other was dropped'],['byhand','Started by hand'],['ready','Can start now']].forEach(([k,l])=>{const b=mk('button','',l);b.setAttribute('aria-pressed',String(k===s));b.onclick=()=>{location.search='?s='+k};pc.append(b)})}
})();
