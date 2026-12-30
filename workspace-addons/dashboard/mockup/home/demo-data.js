/* One snapshot shared by every editable screen. No synthetic live events. */
(()=>{
const data=window.demoData=Object.freeze({needs:3,helper:'Helper',newsletter:{title:'Plan the autumn newsletter',owner:'Anna',minutes:23,progress:'3 of 4 steps'},survey:{title:'Summarise the customer survey',owner:'Anna',finished:'12:26'},sign:{title:'Prepare the new opening hours sign',owner:'Anna',finished:'12:32'},typo:{title:'Fix the typo on the opening hours page',owner:'Anna',finished:'12:27'},question:{title:'Which supplier for the gift boxes?',owner:'Ben',minutes:27}});
const state=new URLSearchParams(location.search).get('state')||'loaded';
document.querySelectorAll('.sidebar .count,#waitn').forEach(e=>{e.textContent=state==='empty'?'0':data.needs;e.setAttribute('aria-label',e.textContent+' need you')});
const main=document.querySelector('main');if(!main)return;
const heading=main.querySelector('.page-header,.page-heading,.ticket-heading,.fhead');
// The top bar already says "Updated just now": no second line in the page heading (one page frame).
if(!main.querySelector('h1')){const h=document.createElement('header');h.className='page-header';h.innerHTML='<div><h1>Tickets</h1><p>Every ticket, from Backlog to Done.</p></div>';main.prepend(h)}
const thumb='<span class="preview-thumbnail" aria-label="Preview of survey summary"><span>Survey</span><i></i><i></i><i></i></span>';
document.querySelectorAll('[data-ticket]').forEach(row=>{const title=row.dataset.title||'';const owner=/gift boxes|workshop|logo|thank-you|customer emails/.test(title)?'Ben':'Anna';const agent=row.querySelector('.agent-chip');if(agent)agent.textContent=owner;const cells=row.matches('tr')?[...row.children].filter(c=>!c.classList.contains('pick-cell')):[],cell=cells[2]||null;if(cell)cell.textContent=owner;const info=row.querySelector('.attention-line');if(info&&title.includes('gift boxes'))info.textContent='Question for you · asked 27 min ago';if(title.includes('opening hours sign')&&!row.textContent.includes('Changes to add')){const a=document.createElement('a');a.className='meta warn';a.href='../ticket/ticket-done.html#changes';a.textContent='Changes to add';(row.matches('tr')?cells[0]:row).append(a)}});
document.querySelectorAll('#helper').forEach(e=>{e.setAttribute('aria-label','Person');for(const o of e.options){o.textContent=o.value==='all'?'Everyone':o.value==='A'?'Anna':'Ben'}});
document.querySelectorAll('.file-type').forEach(e=>{if(e.textContent.trim()==='HTML')e.innerHTML='▤'});
if(location.pathname.endsWith('ticket-done.html')){const story=document.querySelector('#story-loaded');if(story){const box=document.createElement('section');box.id='changes';box.className='card decision';box.innerHTML='<h2>Changes to add</h2><p>Apply the changes from “Prepare the new opening hours sign” to your files?</p><button class="btn primary sm">Apply changes</button><p role="status" class="meta"></p>';box.querySelector('button').onclick=e=>{e.target.disabled=true;box.querySelector('[role=status]').textContent='Changes added in this preview.'};story.prepend(box)}}
})();
(()=>{const d=window.demoData;const values={'newsletter-time':d.newsletter.minutes+' min ago','newsletter-duration':d.newsletter.minutes+' min','survey-time':d.survey.finished,'sign-time':d.sign.finished,'typo-time':d.typo.finished};document.querySelectorAll('[data-demo]').forEach(e=>e.textContent=values[e.dataset.demo]||'');})();
(()=>{
 const d=window.demoData;
 const facts={
 'plan the autumn newsletter':['Anna','Helper working','23 min ago','3 of 4 steps'],
 'book the spring workshop room':['Ben','Helper working','24 min ago','1 of 3 steps'],
 'update the price list':['Anna','Helper working','24 min ago','2 of 3 steps'],
 'which supplier for the gift boxes?':['Ben','Question for you · asked 27 min ago','27 min ago','Needs you'],
 'summarise the customer survey':['Anna','Check · Finished '+d.survey.finished,d.survey.finished,'2 of 2 steps'],
 'prepare the new opening hours sign':['Anna','Changes to add',d.sign.finished,'2 of 2 steps'],
 'fix the typo on the opening hours page':['Anna','Done',d.typo.finished,'1 of 1 steps'],
 'set up the weekly sales report':['Anna','To do','Added yesterday','0 of 2 steps'],
 'redesign the logo':['Ben','Paused','2 days ago','1 of 2 steps'],
 'thank-you notes for our top customers':['Ben','To do','Added Mon','To do'],
 'answer customer emails from last week':['Ben','To do','Added Mon','To do']};
 document.querySelectorAll('[data-ticket]').forEach(row=>{const fact=facts[row.dataset.title];if(!fact)return;if(row.matches('tr')){const cells=[...row.children].filter(c=>!c.classList.contains('pick-cell'));cells[2].textContent=fact[0];if(cells[4]&&!cells[4].classList.contains('ticket-mark'))cells[4].textContent=fact[2];/* the Tickets list ends in the state mark (O-15 C), not a Last change cell */if(!cells[0].querySelector('.ticket-info')){const sub=document.createElement('div');sub.className='meta ticket-info';sub.textContent=fact[1];cells[0].append(sub)}}});
})();

// ORCH-2954: the existing Home notice row when a device pairs again (?device-key). ORCH-5547: the same row when the relay
// accepts this computer no more (?relay-refused) and when messages wait for a workspace's new key (?workspace-key).
const RELAY_ROWS = {
  'device-key': 'Browser paired again and cannot answer yet. Open Relay, Contacts to accept it.',
  'relay-refused': 'The relay no longer accepts this workspace\'s access key. Ask your admin for a new one, then connect again. It may have moved to another computer. To use it here, open Settings, Relay.',
  'workspace-key': '2 messages from Shop wait: its key changed. If it moved to another computer, open Relay, Contacts to accept it.',
};
for (const [name, text] of Object.entries(RELAY_ROWS)) {
  if (!new URLSearchParams(location.search).has(name)) continue;
  const row = document.createElement('div');
  row.className = 'card-row home-need need-acts';
  row.innerHTML = '<div class="grow"><p></p><p class="meta">Relay</p></div><div class="acts"><button class="btn quiet sm" type="button">Later</button></div>';
  row.querySelector('p').textContent = text;
  row.querySelector('button').onclick = () => row.remove();
  document.querySelector('[data-key="needs-notes-card"]').prepend(row);
  row.scrollIntoView({block:'center'});
}
/* ORCH-6688: ?sync-allow a held add-on value from another computer; ?sync-allow=many three settings at once. */
const HELD_ROWS = {
  '': 'Plan the autumn newsletter (DEMO-12): another computer changed Pull requests: Merge when green from “Off” to “On”. Allow?',
  many: 'Weekly sales report (DEMO-31): another computer changed Automation: Paused from “Yes” to “No”; Cron from “0 9 * * MON” to “0 7 * * *”; Agent (its value is not shown); also Last run, Next run. Allow? 1 more change waits after this.',
};
const heldRow = HELD_ROWS[new URLSearchParams(location.search).get('sync-allow')];
if (heldRow) {
  const row = document.createElement('div');
  row.className = 'card-row home-need need-acts';
  row.innerHTML = '<div class="grow"><p></p><p class="meta">Backup</p></div><div class="acts"><button class="btn outline sm" type="button">Allow</button><button class="btn outline sm" type="button">Ignore</button></div>';
  row.querySelector('p').textContent = heldRow;
  row.querySelectorAll('button').forEach(b => { b.onclick = () => row.remove(); });
  document.querySelector('[data-key="needs-notes-card"]').prepend(row);
  row.scrollIntoView({block:'center'});
}
