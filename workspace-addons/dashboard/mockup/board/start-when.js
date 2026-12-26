// ORCH-4061 (owner picked variant C of draft ORCH-4055): "＋ Start after a ticket" beside Add files on New ticket.
// The block: which ticket, when it starts (is in Review / is Done), one line what happens; Save becomes Save and wait.
// Product: pages/newticket.js ticketStartWhen; looks: kit .start-when. Save opens ../ticket/ticket-starts-when.html.
(()=>{
const $=s=>document.querySelector(s),P=new URLSearchParams(location.search);
if(!document.body.classList.contains('mk-board-new')||!$('#epic-add'))return;
const mk=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!=null)n.textContent=text;return n};
const TICKETS=[
  {key:'ORCH-12',title:'Pricing page for the spring sale',status:'Working'},
  {key:'ORCH-15',title:'Check the supplier price list',status:'Review'},
  {key:'ORCH-18',title:'Translate the catalogue to French',status:'To do'},
  {key:'ORCH-21',title:'Photos for the new chairs',status:'Needs you'}];
const EVENTS={review:'is in Review',done:'is Done'};
const find=k=>TICKETS.find(t=>t.key===k)||TICKETS[0];
const helper=()=>'your helper';  // ORCH-3743: never the tool's name
const byHand=P.get('auto')==='off';  // ORCH-5105: ?auto=off, nothing here starts it by itself
const saveBtn=$('#save-btn'),saveLine=$('[data-save-line]');let savedLine=saveLine.textContent,on=false;
function setURL(k,v){const u=new URL(location.href);if(v==null)u.searchParams.delete(k);else u.searchParams.set(k,v);try{history.replaceState(null,'',u)}catch{}}
const already=(t,e)=>e==='review'?t.status==='Review':false;

const box=mk('div','start-when');box.id='start-when';box.hidden=true;
const head=mk('div','start-when-head'),rm=mk('button','btn ghost sm','Remove');rm.type='button';
head.append(mk('h3','',byHand?'Wait until':'Start by itself when'),rm);
const row=mk('div','start-when-row');
const l1=mk('label','','Ticket'),sel=mk('select','input');sel.id='start-when-ticket';l1.htmlFor=sel.id;
TICKETS.forEach(t=>{const o=mk('option','',t.key+' · '+t.title+' · '+t.status);o.value=t.key;sel.append(o)});l1.append(sel);
const l2=mk('label','','When it'),ev=mk('select','input');ev.id='start-when-on';l2.htmlFor=ev.id;
Object.entries(EVENTS).forEach(([k,t])=>{const o=mk('option','',t);o.value=k;ev.append(o)});l2.append(ev);
row.append(l1,l2);
const line=mk('p','meta start-when-line');line.setAttribute('role','status');
box.append(head,row,line);
const btn=mk('button','btn outline sm','＋ Start after a ticket');btn.type='button';btn.setAttribute('aria-expanded','false');btn.setAttribute('aria-controls','start-when');
$('#epic-add').after(btn);$('.new-ticket-file-hint').after(box);

function say(){
  const t=find(sel.value),e=ev.value,who=helper(),now=already(t,e);
  line.className='meta start-when-line'+(now?' warn':'');
  line.textContent=now?t.key+' is already in Review: '+who+' starts as soon as you save.':t.key+' is '+t.status+' now. This ticket waits'+(byHand?'. When '+t.key+' '+EVENTS[e]+', open this ticket and press Start now.':'; '+who+' starts when '+t.key+' '+EVENTS[e]+' and gets its summary and results.');
  if(on){saveBtn.textContent=now?'Save and start':'Save and wait';saveLine.textContent=now?'Your helper begins at once. This uses paid helper time.':'Costs nothing now. When it starts it uses paid helper time.'}
}
function use(yes){
  on=yes;box.hidden=!yes;btn.hidden=yes;btn.setAttribute('aria-expanded',String(yes));
  const cell=$('[data-start-cell]');if(cell&&document.body.dataset.helper!=='none')cell.hidden=yes;
  if(yes){[sel,ev].forEach(x=>window.UI?.select?.enhance?.(x));say()}else{saveBtn.textContent='Save ticket';saveLine.textContent=savedLine}
  setURL('after',yes?sel.value:null);
}
btn.onclick=()=>{use(true);sel.focus()};rm.onclick=()=>{use(false);btn.focus()};
sel.onchange=ev.onchange=()=>{say();setURL('after',sel.value)};
document.querySelectorAll('[name=helper]').forEach(r=>r.addEventListener('change',()=>{if(!on)savedLine=saveLine.textContent;say()}));
if(P.get('after')){sel.value=find(P.get('after')).key;use(true);window.UI?.select?.sync?.()}

// Save: the waiting ticket (or, with the other ticket already there, the working ticket)
$('#ticket-form').addEventListener('submit',e=>{
  if(!on||!$('#request').value.trim())return;  // without the choice the page's own Save runs
  e.preventDefault();e.stopImmediatePropagation();
  const t=find(sel.value);
  location.href=already(t,ev.value)?'../ticket/ticket-working.html':'../ticket/ticket-starts-when.html?s=waiting&ref='+t.key+'&on='+ev.value;
},true);
})();
